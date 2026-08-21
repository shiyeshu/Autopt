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
  { path: '/settings', name: 'settings', component: () => import('../views/SettingsView.vue'), meta: { title: '系统设置' } },
  { path: '/agents', name: 'agents', component: () => import('../views/AgentsView.vue'), meta: { title: 'Agent 管理' } },
  { path: '/skills', name: 'skills', component: () => import('../views/SkillsView.vue'), meta: { title: 'Skills 技能' } },
  { path: '/rag', name: 'rag', component: () => import('../views/RagView.vue'), meta: { title: 'RAG 知识库' } },
]

const router = createRouter({
  history: createWebHistory(),
  routes,
})

export default router
