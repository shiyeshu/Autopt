import { reactive } from 'vue'

// 全局轻量状态（主题 / 任务状态 / 恢复会话预填目标）
export const appStore = reactive({
  theme: 'dark', // 默认暗色调，可在顶栏切换
  mission: {
    running: false,
    status: 'idle', // idle / running / stopping / completed / failed
    report: { md: '', html: '' },
    last_error: '',
    target: '',
  },
  resumeTarget: '',
  resumeTaskId: null, // 历史会话"恢复"携带的任务 id（点开始时延续该任务上下文）
  resumeRequirement: '', // 历史会话"恢复"输入的需求（随新任务持久化，交指挥官）
  token: localStorage.getItem('autopt-token') || '',
  username: localStorage.getItem('autopt-user') || '',
  // 多任务：任务列表 + 当前聚焦任务
  missions: [],
  currentTaskId: null,

  get isLoggedIn() {
    return !!this.token
  },

  setAuth(token, username) {
    this.token = token
    this.username = username
    localStorage.setItem('autopt-token', token)
    localStorage.setItem('autopt-user', username || '')
  },

  clearAuth() {
    this.token = ''
    this.username = ''
    localStorage.removeItem('autopt-token')
    localStorage.removeItem('autopt-user')
  },

  applyTheme() {
    document.documentElement.classList.toggle('dark', this.theme === 'dark')
    localStorage.setItem('autopt-theme', this.theme)
  },

  toggleTheme() {
    this.theme = this.theme === 'dark' ? 'light' : 'dark'
    this.applyTheme()
  },

  updateMission(payload) {
    if (payload && typeof payload === 'object') {
      this.mission = { ...this.mission, ...payload }
    }
  },
})
