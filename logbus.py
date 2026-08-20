# logbus.py - 内存日志管道（方案 D：写日志时同步广播给 WebSocket 客户端）
#
# 作用：Agent 写日志时，除照常落盘外，同步 append 到内存环形缓冲并广播给
#       /ws/logs 客户端；多任务并发下日志按 task_id 分流，客户端订阅单个任务。
#
# 内存占用：环形缓冲固定 2000 条（约 1-2MB），永不增长。
import asyncio
import collections
import json
import threading

MAX_RECORDS = 2000      # 环形缓冲上限（条）
MAX_TEXT_LEN = 2000     # 单行文本上限（字符）
QUEUE_SIZE = 1000       # 每客户端发送队列上限（条）


class LogBus:
    """线程安全的内存日志总线（全局单例 logbus）。"""

    def __init__(self, max_records: int = MAX_RECORDS):
        self._lock = threading.Lock()
        self._records: collections.deque = collections.deque(maxlen=max_records)
        self._seq = 0
        self._clients: dict = {}   # asyncio.Queue -> 订阅的 task_id（None=订阅全部日志）
        self._loop = None          # 主事件循环（由 server 启动时注入）

    # ---------- 事件循环绑定 ----------
    def attach_loop(self, loop):
        """由 FastAPI startup 注入主事件循环，供跨线程投递广播。"""
        self._loop = loop

    # ---------- 写入 ----------
    def append(self, source: str, text: str, task_id=None):
        """写日志：入内存缓冲 + 广播。source: ui / core；task_id: 归属任务。"""
        text = str(text)[:MAX_TEXT_LEN]
        with self._lock:
            self._seq += 1
            rec = {"seq": self._seq, "source": source, "text": text, "task_id": task_id}
            self._records.append(rec)
            queues = [
                q for q, sub in self._clients.items()
                if sub is None or sub == task_id
            ]
        self._broadcast_to(queues, {"type": "log", **rec})

    def broadcast_mission(self, payload: dict, task_id=None):
        """广播任务状态事件（发给所有客户端，前端任务列表需要全部状态）。"""
        if task_id is not None:
            payload = {**payload, "task_id": task_id}
        self.broadcast({"type": "mission", **payload})

    def broadcast(self, msg: dict):
        """广播给所有客户端。"""
        data = json.dumps(msg, ensure_ascii=False)
        with self._lock:
            queues = list(self._clients.keys())
        self._broadcast_to(queues, data)

    def _broadcast_to(self, queues, msg):
        """跨线程把消息投递到指定客户端队列（队列满则丢弃，不阻塞写日志）。"""
        if isinstance(msg, dict):
            data = json.dumps(msg, ensure_ascii=False)
        else:
            data = msg
        loop = self._loop
        if loop is None or loop.is_closed() or not queues:
            return
        for q in queues:
            try:
                loop.call_soon_threadsafe(q.put_nowait, data)
            except Exception:
                pass

    # ---------- 客户端管理（在事件循环线程调用） ----------
    async def handle_connection(self, ws, task_id=None):
        """WS 端点主流程：注册(订阅 task_id) → hello → resume 补齐 → ping → 清理。"""
        queue: asyncio.Queue = asyncio.Queue(maxsize=QUEUE_SIZE)
        with self._lock:
            self._clients[queue] = task_id
        writer = asyncio.create_task(self._writer(ws, queue))
        try:
            await ws.send_text(
                json.dumps({"type": "hello", "seq": self.current_seq()}, ensure_ascii=False)
            )
            while True:
                raw = await ws.receive_text()
                try:
                    msg = json.loads(raw)
                except Exception:
                    continue
                mtype = msg.get("type")
                if mtype == "resume":
                    # 断线重连：按 last_seq 补齐缺口；滚出缓冲则让前端回退文件补齐。
                    # last_seq<=0 表示新页面首连：不推历史，保持"终端默认空"。
                    last_seq = int(msg.get("last_seq", 0) or 0)
                    if last_seq <= 0:
                        continue
                    records = self.get_after(last_seq, task_id)
                    if records is None:
                        await ws.send_text(json.dumps({"type": "resync"}))
                    else:
                        for r in records:
                            await ws.send_text(json.dumps({"type": "log", **r}, ensure_ascii=False))
                elif mtype == "ping":
                    await ws.send_text(json.dumps({"type": "pong"}))
        except Exception:
            pass
        finally:
            writer.cancel()
            with self._lock:
                self._clients.pop(queue, None)

    async def _writer(self, ws, queue: asyncio.Queue):
        """单连接发送协程：串行消费队列，保证发送顺序。"""
        while True:
            data = await queue.get()
            if data is None:
                break
            try:
                await ws.send_text(data)
            except Exception:
                break

    # ---------- 查询 ----------
    def current_seq(self) -> int:
        with self._lock:
            return self._seq

    def get_after(self, seq: int, task_id=None):
        """返回 seq 之后、属于 task_id 的记录；缺口已滚出环形缓冲返回 None。"""
        with self._lock:
            if seq >= self._seq:
                return []
            if not self._records:
                return []
            first = self._records[0]["seq"]
            if seq < first - 1:
                return None
            return [r for r in self._records if r["seq"] > seq and (task_id is None or r.get("task_id") == task_id)]

    def clear(self, task_id=None):
        """清空缓冲（task_id=None 清全部；任务启动时清对应任务）。"""
        with self._lock:
            if task_id is None:
                self._records.clear()
            else:
                self._records = collections.deque(
                    (r for r in self._records if r.get("task_id") != task_id),
                    maxlen=self._records.maxlen,
                )


# 全局单例
logbus = LogBus()
