import { createRouter, createWebHistory } from 'vue-router'

const routes = [
  { path: '/login', redirect: '/mission' },
  { path: '/', name: 'dashboard', component: () => import('../views/DashboardView.vue'), meta: { title: '仪表盘' } },
  { path: '/mission', name: 'mission', component: () => import('../views/MissionView.vue'), meta: { title: '任务控制台' } },
  { path: '/scenes', name: 'scenes', component: () => import('../views/SceneView.vue'), meta: { title: '任务场景' } },
  { path: '/projects', name: 'projects', component: () => import('../views/ProjectsView.vue'), meta: { title: '项目与资产' } },
  { path: '/history', name: 'history', component: () => import('../views/HistoryView.vue'), meta: { title: '历史会话' } },
  { path: '/reports', name: 'reports', component: () => import('../views/ReportsView.vue'), meta: { title: '报告中心' } },
  { path: '/consult', name: 'consult', component: () => import('../views/ConsultView.vue'), meta: { title: '任务咨询' } },
  // 系统设置拆分为三个独立页面（旧 /settings 兼容跳转）
  { path: '/settings', redirect: '/settings/model' },
  { path: '/settings/model', name: 'settings-model', component: () => import('../views/SettingsModelView.vue'), meta: { title: '模型配置' } },
  { path: '/settings/external', name: 'settings-external', component: () => import('../views/SettingsExternalView.vue'), meta: { title: '外部调用' } },
  { path: '/settings/account', name: 'settings-account', component: () => import('../views/SettingsAccountView.vue'), meta: { title: '账号安全' } },
  { path: '/agents', name: 'agents', component: () => import('../views/AgentsView.vue'), meta: { title: 'Agent 管理' } },
  { path: '/skills', name: 'skills', component: () => import('../views/SkillsView.vue'), meta: { title: 'Skills 技能' } },
  { path: '/rag', name: 'rag', component: () => import('../views/RagView.vue'), meta: { title: 'RAG 知识库' } },
]

const router = createRouter({
  history: createWebHistory(),
  routes,
})

export default router
