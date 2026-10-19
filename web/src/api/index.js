import axios from 'axios'

// 统一 API 客户端：所有请求走 /api，错误统一提示
const api = axios.create({
  baseURL: '/api',
  timeout: 120000,
})

// 请求拦截：附带登录 token
api.interceptors.request.use((config) => {
  const token = localStorage.getItem('autopt-token')
  if (token) {
    config.headers.Authorization = `Bearer ${token}`
  }
  return config
})

api.interceptors.response.use(
  (res) => res,
  (err) => {
    // 401 未登录：清 token 跳登录页
    if (err?.response?.status === 401 && !err.config?.skipAuthRedirect) {
      localStorage.removeItem('autopt-token')
      localStorage.removeItem('autopt-user')
      if (window.location.pathname !== '/login') {
        window.location.href = '/login'
      }
    }
    const detail = err?.response?.data?.detail
    const msg = detail || err?.message || '请求失败'
    if (!err.config?.silent) {
      ElMessage.error(typeof msg === 'string' ? msg : JSON.stringify(msg))
    }
    return Promise.reject(err)
  }
)

export default api

// 下载/预览类 URL：window.open / iframe 无法带 Authorization header，
// 统一附加 query token（后端 middleware 同时支持 header 与 query 两种方式）
function withToken(path) {
  const token = localStorage.getItem('autopt-token') || ''
  if (!token) return path
  const sep = path.includes('?') ? '&' : '?'
  return `${path}${sep}token=${encodeURIComponent(token)}`
}

// ==================== 鉴权 ====================
export const authApi = {
  login(username, password) {
    return api.post('/auth/login', { username, password }, { skipAuthRedirect: true })
  },
  logout() {
    return api.post('/auth/logout', {})
  },
  me() {
    return api.get('/auth/me', { silent: true, skipAuthRedirect: true })
  },
  changePassword(oldPassword, newPassword) {
    return api.post('/auth/password', { old_password: oldPassword, new_password: newPassword })
  },
  changeUsername(password, newUsername) {
    return api.post('/auth/username', { password, new_username: newUsername })
  },
}

// ==================== 任务 / 日志 ====================
export const missionApi = {
  start(payload) {
    return api.post('/mission/start', payload, { silent: true })
  },
  stop(taskId) {
    return api.post('/mission/stop', {}, {
      params: taskId ? { task_id: taskId } : {},
      silent: true,
    })
  },
  status(taskId) {
    return api.get('/mission/status', {
      params: taskId ? { task_id: taskId } : {},
      silent: true,
    })
  },
  list() {
    // 所有任务状态（任务列表：运行中 + 最近任务）
    return api.get('/missions', { silent: true })
  },
  // 统一用户输入：运行中=插话；已停止=继续（恢复+追加需求）
  taskInput(taskId, content, rounds, budgets) {
    return api.post(`/tasks/${taskId}/input`, {
      content,
      ...(rounds != null ? { rounds } : {}),
      ...(budgets ? { budgets } : {}),
    })
  },
  interrupt(text, taskId) {
    // 兼容壳：旧调用转统一机制
    return api.post('/interrupt', { text }, {
      params: taskId ? { task_id: taskId } : {},
    })
  },
  pollLogs(position, size, metaOnly, taskId) {
    return api.get('/logs/poll', {
      params: {
        position,
        size,
        meta_only: metaOnly || 0,
        ...(taskId ? { task_id: taskId } : {}),
      },
      silent: true,
    })
  },
}

// ==================== 项目 / 资产 ====================
export const projectApi = {
  list() {
    return api.get('/projects')
  },
  create(name, description) {
    return api.post('/projects', { name, description })
  },
  remove(id) {
    return api.delete(`/projects/${id}`)
  },
  batchRemove(ids) {
    return api.post('/projects/batch-delete', { ids })
  },
  assets(id) {
    return api.get(`/projects/${id}/assets`)
  },
  deleteAsset(id) {
    return api.delete(`/assets/${id}`)
  },
  batchDeleteAssets(ids) {
    return api.post('/assets/batch-delete', { ids })
  },
}

// ==================== 历史会话 ====================
export const taskApi = {
  list(projectId) {
    return api.get('/tasks', { params: { project_id: projectId }, silent: true })
  },
  get(id) {
    return api.get(`/tasks/${id}`)
  },
  messages(id) {
    return api.get(`/tasks/${id}/messages`)
  },
  assets(id) {
    return api.get(`/tasks/${id}/assets`, { silent: true })
  },
  remove(id) {
    return api.delete(`/tasks/${id}`)
  },
  batchRemove(ids) {
    return api.post('/tasks/batch-delete', { ids })
  },
  resume(id, requirement, target) {
    return api.post(`/tasks/${id}/resume`, { requirement, target })
  },
}

// ==================== 报告 ====================
export const reportApi = {
  list() {
    return api.get('/reports')
  },
  remove(names) {
    return api.delete('/reports', { data: { names }, silent: true })
  },
  fileUrl(name, download) {
    // download=1 触发下载(attachment)；默认 inline 供 iframe 预览
    const q = download ? '&download=1' : ''
    return withToken(`/api/reports/file?name=${encodeURIComponent(name)}${q}`)
  },
  exportUrl(name, format) {
    return withToken(`/api/reports/export?name=${encodeURIComponent(name)}&format=${format}`)
  },
  // 专项报告助手（按场景倾向生成 Markdown 专项报告）
  assistant(taskId, sceneId, extraNotes) {
    return api.post('/reports/assistant', {
      task_id: taskId,
      scene_id: sceneId || null,
      extra_notes: extraNotes || '',
    })
  },
}

// ==================== 任务咨询（独立功能） ====================
export const consultApi = {
  ask(taskId, question) {
    return api.post(`/consult/${taskId}/ask`, { question })
  },
}

// ==================== 漏洞库 ====================
export const vulnApi = {
  lookup(cve) {
    return api.get(`/vuln/${encodeURIComponent(cve)}`)
  },
}

// ==================== 场景（任务类型） ====================
export const sceneApi = {
  list() {
    return api.get('/scenes')
  },
  create(payload) {
    return api.post('/scenes', payload)
  },
  remove(id) {
    return api.delete(`/scenes/${id}`)
  },
  batchRemove(ids) {
    return api.post('/scenes/batch-delete', { ids })
  },
}

// ==================== 设置 ====================
export const settingsApi = {
  evidence(taskId, eventId) { return api.get(`/tasks/${taskId}/evidence/${encodeURIComponent(eventId)}`) },
  catalog() { return api.get('/tools/catalog') },
  discover() { return api.post('/tools/discover') },
  env() {
    return api.get('/settings/env')
  },
  save(updates) {
    return api.post('/settings/env', { updates })
  },
}

// ==================== 外部调用 API Key ====================
export const apiKeyApi = {
  list() {
    return api.get('/api-keys', { silent: true })
  },
  // 创建成功返回 { ok, id, name, key, scopes, prefix }，明文 key 只返回这一次
  create(name, scopes) {
    return api.post('/api-keys', { name, scopes })
  },
  remove(id) {
    return api.delete(`/api-keys/${id}`)
  },
  toggle(id) {
    return api.post(`/api-keys/${id}/toggle`)
  },
  logs(limit) {
    return api.get('/api-keys/logs', { params: { limit: limit || 100 }, silent: true })
  },
}

// ==================== Agent ====================
export const agentApi = {
  list() {
    return api.get('/agents')
  },
  create(payload) {
    return api.post('/agents', payload)
  },
  update(key, payload) {
    return api.put(`/agents/${key}`, payload)
  },
  remove(key) {
    return api.delete(`/agents/${key}`)
  },
  toggle(key) {
    return api.post(`/agents/${key}/toggle`)
  },
  templateUrl() {
    return withToken('/api/agents/template')
  },
  importFile(file) {
    const fd = new FormData()
    fd.append('file', file)
    return api.post('/agents/import', fd)
  },
}

// ==================== Skill ====================
export const skillApi = {
  list() {
    return api.get('/skills')
  },
  create(payload) {
    // payload: { name, title, description, content, files: File[] }
    const fd = new FormData()
    fd.append('name', payload.name || '')
    fd.append('title', payload.title || '')
    fd.append('description', payload.description || '')
    fd.append('content', payload.content || '')
    if (payload.files && payload.files.length) {
      for (const f of payload.files) fd.append('files', f)
    }
    return api.post('/skills', fd)
  },
  scan() {
    return api.post('/skills/scan')
  },
  // 导入 zip 压缩包
  importZip(file) {
    const fd = new FormData()
    fd.append('file', file)
    return api.post('/skills/import', fd)
  },
  // 导入文件夹（多文件，filename 携带相对路径）
  importFolder(fileList) {
    const fd = new FormData()
    for (const f of fileList) fd.append('files', f, f.webkitRelativePath || f.name)
    return api.post('/skills/import', fd)
  },
  remove(name) {
    return api.delete(`/skills/${name}`)
  },
  toggle(name) {
    return api.post(`/skills/${name}/toggle`)
  },
  exportUrl(name) {
    return name
      ? withToken(`/api/skills/export?name=${encodeURIComponent(name)}`)
      : withToken('/api/skills/export')
  },
}

// ==================== RAG ====================
export const ragApi = {
  status() {
    return api.get('/rag/status')
  },
  entries(category) {
    return api.get('/rag/entries', { params: { category }, silent: true })
  },
  removeEntry(id) {
    return api.delete(`/rag/entries/${id}`)
  },
  batchRemoveEntries(ids) {
    return api.post('/rag/entries/batch-delete', { ids })
  },
  addEntry(title, content, category) {
    return api.post('/rag/entries', { title, content, category })
  },
  collect(taskId, taskTitle) {
    return api.post('/rag/collect', { task_id: taskId, task_title: taskTitle })
  },
  rebuild() {
    return api.post('/rag/rebuild')
  },
  search(query, limit, category) {
    return api.post('/rag/search', { query, limit, category })
  },
  exportUrl() {
    return withToken('/api/rag/export')
  },
  importFile(file) {
    const fd = new FormData()
    fd.append('file', file)
    return api.post('/rag/import', fd)
  },
}

// ==================== 概览 ====================
export const overviewApi = {
  get() {
    return api.get('/overview', { silent: true })
  },
}
