"""Group formats and older snapshots into one report per task."""
from pathlib import Path
from datetime import datetime
import re


def report_identity(path: Path) -> tuple[str, str]:
    match = re.fullmatch(r"autopt_\d{8}_\d{6}_(.+)_task(\d+)(?:_e\d+)?", path.stem)
    if match:
        return f"task-{match[2]}", match[1]
    match = re.fullmatch(r"autopt_\d{8}_\d{6}_(.+)", path.stem)
    return path.stem, match[1] if match else path.stem


def list_report_groups(directory: Path) -> list[dict]:
    if not directory.exists():
        return []
    files = sorted((p for p in directory.iterdir() if p.is_file() and p.suffix.lower() in {".md", ".html"}),
                   key=lambda p: (p.stat().st_mtime_ns, p.name), reverse=True)
    groups = {}
    for path in files:
        key, target = report_identity(path)
        group = groups.setdefault(key, {"group": key, "target": target,
            "time": datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
            "files": [], "md": None, "html": None, "_stem": path.stem})
        # Preview/export formats must come from the same latest snapshot.
        if path.stem == group["_stem"]:
            group[path.suffix.lower().lstrip(".")] = path.name
        group["files"].append({"name": path.name, "type": path.suffix.lower().lstrip("."), "size": path.stat().st_size})
    for group in groups.values():
        group.pop("_stem")
    return list(groups.values())
