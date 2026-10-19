// composables/useTerminalSocket.js
// 方案D: WebSocket 实时日志客户端（断线自动重连 + seq 补齐 + 轮询降级）
// 多任务: taskId 订阅指定任务的日志流，切换任务时自动重连
import { ref, unref, watch, onMounted, onBeforeUnmount } from 'vue'

export function useTerminalSocket({ taskId, onLog, onMission, onResync }) {
  const connected = ref(false)
  const reconnecting = ref(false)
  const degraded = ref(false) // 已降级为轮询

  let ws = null
  let lastSeq = 0
  let closed = false
  let retry = 0
  let heartbeat = null
  let pollTimer = null
  let pollFailedCount = 0

  // ---------- WebSocket 主路径 ----------
  function connect() {
    if (closed) return
    const proto = location.protocol === 'https:' ? 'wss' : 'ws'
    const token = localStorage.getItem('autopt-token') || ''
    let url = `${proto}://${location.host}/ws/logs?token=${encodeURIComponent(token)}`
    if (unref(taskId)) {
      url += `&task_id=${encodeURIComponent(unref(taskId))}`
    }
    try {
      ws = new WebSocket(url)
    } catch (e) {
      fallbackToPolling()
      return
    }
    const socket = ws

    ws.onopen = () => {
      if (socket !== ws || closed) return
      connected.value = true
      reconnecting.value = false
      retry = 0
      // 重连时携带 last_seq，服务端增量补齐缺口
      ws.send(JSON.stringify({ type: 'resume', last_seq: lastSeq }))
      heartbeat = setInterval(() => {
        if (ws && ws.readyState === 1) ws.send(JSON.stringify({ type: 'ping' }))
      }, 25000)
    }

    ws.onmessage = (e) => {
      if (socket !== ws || closed) return
      let msg
      try {
        msg = JSON.parse(e.data)
      } catch (err) {
        return
      }
      switch (msg.type) {
        case 'hello':
          lastSeq = msg.seq || 0
          break
        case 'log':
          lastSeq = msg.seq
          onLog && onLog(msg)
          break
        case 'mission':
          onMission && onMission(msg)
          break
        case 'resync':
          // 缺口已滚出内存缓冲 → 用文件轮询补齐一次
          onResync && onResync()
          break
        case 'pong':
          break
        default:
          break
      }
    }

    ws.onclose = () => {
      if (socket !== ws || closed) return
      connected.value = false
      clearInterval(heartbeat)
      if (!closed) {
        reconnecting.value = true
        retry = Math.min(retry + 1, 8)
        if (retry >= 4) {
          // 多次失败降级为轮询（老环境/代理不支持 WS 时仍可用）
          degraded.value = true
          fallbackToPolling()
        } else {
          setTimeout(connect, 1000 * retry)
        }
      }
    }

    ws.onerror = () => {
      try {
        ws.close()
      } catch (err) {
        /* ignore */
      }
    }
  }

  // ---------- 降级轮询路径（与旧实现一致） ----------
  let position = 0
  let size = 0

  function fallbackToPolling() {
    if (closed || pollTimer) return
    degraded.value = true
    const tick = async () => {
      if (closed) return
      try {
        const token = localStorage.getItem('autopt-token') || ''
        let url = `/api/logs/poll?position=${position}&size=${size}&meta_only=0`
        if (unref(taskId)) url += `&task_id=${encodeURIComponent(unref(taskId))}`
        const res = await fetch(url, { headers: { Authorization: `Bearer ${token}` } })
        if (res.status === 401) {
          window.location.href = '/login'
          return
        }
        const data = await res.json()
        if (data.content) {
          for (const line of String(data.content).split('\n')) {
            onLog && onLog({ text: line })
          }
        }
        position = data.position || 0
        size = data.size || 0
        if (data.mission) onMission && onMission(data.mission)
        pollFailedCount = 0
        // 若 WS 未真正失败（降级是暂时的），尝试恢复
        if (pollFailedCount === 0 && retry < 4 && !closed && !ws) {
          // 不做自动恢复，保持轮询直到页面刷新（简单可靠）
        }
      } catch (e) {
        pollFailedCount++
      }
      if (!closed) pollTimer = setTimeout(tick, 2000)
    }
    pollTimer = setTimeout(tick, 200)
  }

  function stopPolling() {
    clearTimeout(pollTimer)
    pollTimer = null
  }

  function close() {
    closed = true
    clearInterval(heartbeat)
    stopPolling()
    try {
      if (ws) ws.close()
    } catch (err) {
      /* ignore */
    }
  }

  // 切换任务：断开并重连（lastSeq 重置为 0，新任务不推历史）
  watch(
    () => unref(taskId),
    (n, o) => {
      if (n === o) return
      closed = true
      clearInterval(heartbeat)
      stopPolling()
      try {
        if (ws) ws.close()
      } catch (err) {
        /* ignore */
      }
      lastSeq = 0
      position = 0
      size = 0
      retry = 0
      closed = false
      connect()
    }
  )

  onMounted(connect)
  onBeforeUnmount(close)

  return { connected, reconnecting, degraded }
}
