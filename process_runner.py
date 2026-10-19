"""Bounded argv execution shared by catalog probes and mission tools."""
from __future__ import annotations

import os
import subprocess
import tempfile
import time
from pathlib import Path

from execution_gateway import ToolRunResult


def run_argv(argv: list[str], cwd: str, timeout: float = 30, stop_event=None,
             output_limit: int = 2_000_000, input_text: str | None = None) -> ToolRunResult:
    from task_logging import register_proc, unregister_proc
    started = time.monotonic()
    proc = None
    status = "spawn_error"
    try:
        with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
            options = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {"start_new_session": True}
            proc = subprocess.Popen(argv, cwd=str(Path(cwd).resolve()), stdin=subprocess.PIPE if input_text is not None else subprocess.DEVNULL,
                                    stdout=out, stderr=err, shell=False, **options)
            register_proc(proc)
            if input_text is not None:
                proc.stdin.write(input_text.encode("utf-8"))
                proc.stdin.close()
            while proc.poll() is None:
                if stop_event is not None and stop_event.is_set():
                    status = "cancelled"
                    break
                if time.monotonic() - started >= timeout:
                    status = "timeout"
                    break
                if os.fstat(out.fileno()).st_size + os.fstat(err.fileno()).st_size > output_limit:
                    status = "nonzero"
                    break
                time.sleep(0.05)
            if proc.poll() is None:
                if os.name == "nt":
                    subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                                   capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW, timeout=5)
                else:
                    import signal
                    os.killpg(proc.pid, signal.SIGKILL)
                proc.wait(timeout=5)
            elif status == "spawn_error":
                status = "success" if proc.returncode == 0 else "nonzero"
            out.seek(0); err.seek(0)
            stdout = out.read(output_limit).decode("utf-8", errors="replace")
            stderr = err.read(min(output_limit, 100000)).decode("utf-8", errors="replace")
            return ToolRunResult(status, proc.returncode, stdout, stderr, time.monotonic() - started,
                                 timed_out=status == "timeout", cancelled=status == "cancelled")
    except Exception as exc:
        if proc is not None and proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)
        return ToolRunResult("spawn_error", None, stderr=str(exc)[:500], duration=time.monotonic() - started)
    finally:
        if proc is not None:
            unregister_proc(proc)
