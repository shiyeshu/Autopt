<template>
  <el-config-provider :locale="zhCn">
    <!-- 未登录：登录页 -->
    <LoginView v-if="!appStore.isLoggedIn" />

    <!-- 已登录：主布局 -->
    <el-container v-else class="app-shell">
    <!-- 侧边栏 -->
    <el-aside :width="collapsed ? '64px' : '220px'" class="app-aside" :class="{ 'mobile-hidden': collapsed }">
      <div class="brand" @click="$router.push('/')">
        <el-icon :size="28" color="#10b981"><Shield /></el-icon>
        <span v-if="!collapsed" class="brand-name">AutoPT</span>
      </div>

      <el-menu
        :default-active="$route.path"
        router
        :collapse="collapsed"
        :collapse-transition="false"
        class="app-menu"
      >
        <!-- 主要功能：一级平铺 -->
        <el-menu-item v-for="item in topItems" :key="item.path" :index="item.path">
          <el-icon><component :is="item.icon" /></el-icon>
          <template #title>{{ item.label }}</template>
        </el-menu-item>

        <!-- 其余功能：可折叠分组 -->
        <el-sub-menu v-for="group in navGroups" :key="group.label" :index="group.label">
          <template #title>
            <el-icon><component :is="group.icon" /></el-icon>
            <span>{{ group.label }}</span>
          </template>
          <el-menu-item v-for="item in group.items" :key="item.path" :index="item.path">
            <el-icon><component :is="item.icon" /></el-icon>
            <template #title>{{ item.label }}</template>
          </el-menu-item>
        </el-sub-menu>
      </el-menu>

      <div class="aside-footer">
        <div class="mission-pill" v-if="appStore.mission.running">
          <span class="pulse-dot"></span>
          <span v-if="!collapsed">{{ missionLabel }}</span>
        </div>
        <div class="mission-pill idle" v-else>
          <span class="pulse-dot idle"></span>
          <span v-if="!collapsed">IDLE</span>
        </div>
        <!-- 收起/展开侧边栏 -->
        <el-tooltip :content="collapsed ? '展开侧边栏' : '收起侧边栏'" placement="right">
          <el-button
            text
            circle
            class="collapse-btn"
            @click="toggleSidebar"
          >
            <el-icon :size="16"><Expand v-if="collapsed" /><Fold v-else /></el-icon>
          </el-button>
        </el-tooltip>
      </div>
    </el-aside>

    <!-- 主区域 -->
    <el-container class="app-main">
      <el-header class="app-topbar" height="52px">
        <div class="topbar-left">
          <el-button text circle @click="toggleSidebar">
            <el-icon :size="18"><Expand v-if="collapsed" /><Fold v-else /></el-icon>
          </el-button>
          <span class="page-title">{{ currentTitle }}</span>
        </div>
        <div class="topbar-right">
          <div class="status-chip" :class="statusClass">
            <span class="status-dot"></span>
            {{ missionLabel }}
          </div>
          <el-tooltip :content="appStore.theme === 'dark' ? '切换到浅色模式' : '切换到深色模式'">
            <el-button text circle @click="appStore.toggleTheme()">
              <el-icon :size="17"><Moon v-if="appStore.theme === 'dark'" /><Sunny v-else /></el-icon>
            </el-button>
          </el-tooltip>
          <el-dropdown @command="onUserCommand">
            <span class="user-chip">
              <el-icon><User /></el-icon>
              <span>{{ appStore.username || 'admin' }}</span>
              <el-icon :size="12"><ArrowDown /></el-icon>
            </span>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item command="logout">退出登录</el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
        </div>
      </el-header>

      <el-main class="app-content">
        <!-- keep-alive 缓存页面组件，消除路由切换重建卡顿；数据刷新由各页 onActivated 负责 -->
        <router-view v-slot="{ Component }">
          <keep-alive :max="8">
            <component :is="Component" />
          </keep-alive>
        </router-view>
      </el-main>
    </el-container>
  </el-container>
  </el-config-provider>
</template>

<script setup>
import { ref, computed, onMounted, onBeforeUnmount } from 'vue'
import { useRoute } from 'vue-router'
import zhCn from 'element-plus/es/locale/lang/zh-cn'
import {
  Odometer,
  Monitor,
  Flag,
  Folder,
  Clock,
  Document,
  ChatDotRound,
  UserFilled,
  Collection,
  Reading,
  Aim,
  Files,
  Setting,
  Cpu,
  Link,
  Lock,
  Expand,
  Fold,
  Moon,
  Sunny,
  User,
  ArrowDown,
} from '@element-plus/icons-vue'
import LoginView from './views/LoginView.vue'
import { authApi } from './api'
import { appStore } from './stores/app'

const route = useRoute()
// 侧边栏收起状态持久化
const smallScreen = window.matchMedia('(max-width: 700px)')
const collapsed = ref(smallScreen.matches || localStorage.getItem('autopt-sidebar') === '1')
const updateScreen = event => { if (event.matches) collapsed.value = true }
onMounted(() => smallScreen.addEventListener('change', updateScreen))
onBeforeUnmount(() => smallScreen.removeEventListener('change', updateScreen))

function toggleSidebar() {
  collapsed.value = !collapsed.value
  localStorage.setItem('autopt-sidebar', collapsed.value ? '1' : '0')
}

// 主要功能：一级平铺（不分组，常驻可见）
const topItems = [
  { path: '/', label: '仪表盘', icon: Odometer },
  { path: '/mission', label: '任务控制台', icon: Monitor },
]

// 其余功能：可折叠一级分组
const navGroups = [
  {
    label: '任务与情报',
    icon: Aim,
    items: [
      { path: '/history', label: '历史会话', icon: Clock },
      { path: '/reports', label: '报告中心', icon: Document },
      { path: '/consult', label: '任务咨询', icon: ChatDotRound },
      { path: '/scenes', label: '任务场景', icon: Flag },
    ],
  },
  {
    label: '资产与知识',
    icon: Files,
    items: [
      { path: '/projects', label: '项目与资产', icon: Folder },
      { path: '/rag', label: 'RAG 知识库', icon: Reading },
      { path: '/skills', label: 'Skills 技能', icon: Collection },
    ],
  },
  {
    label: '系统管理',
    icon: Setting,
    items: [
      { path: '/agents', label: 'Agent 管理', icon: UserFilled },
      { path: '/settings/model', label: '模型配置', icon: Cpu },
      { path: '/settings/external', label: '外部调用', icon: Link },
      { path: '/settings/account', label: '账号安全', icon: Lock },
    ],
  },
]

const currentTitle = computed(() => route.meta?.title || 'AutoPT')

const missionLabel = computed(() => {
  const s = appStore.mission.status
  if (appStore.mission.running) {
    return s === 'stopping' ? 'STOPPING' : 'LIVE'
  }
  if (s === 'completed') return 'COMPLETED'
  if (s === 'failed') return 'FAILED'
  return 'IDLE'
})

const statusClass = computed(() => {
  if (appStore.mission.running) return 'status-running'
  if (appStore.mission.status === 'completed') return 'status-done'
  if (appStore.mission.status === 'failed') return 'status-fail'
  return 'status-idle'
})

async function onUserCommand(cmd) {
  if (cmd === 'logout') {
    try {
      await authApi.logout()
    } catch (e) {
      /* ignore */
    }
    appStore.clearAuth()
    appStore.updateMission({ running: false, status: 'idle' })
  }
}
</script>

<style scoped>
@media (max-width: 700px) {
  .app-aside { position: fixed; left: 0; top: 52px; bottom: 0; z-index: 100; }
  .app-aside.mobile-hidden { display: none; }
  .app-main { min-width: 0; }
  .app-shell .app-topbar { padding: 0 8px; }
  .app-shell .topbar-left, .app-shell .topbar-right { gap: 4px; }
  .page-title { white-space: nowrap; }
  .status-chip { display: none; }
  .app-shell .app-content { padding: 12px; }
}
.app-shell {
  height: 100vh;
  width: 100%;
}

.app-aside {
  background: var(--el-bg-color);
  border-right: 1px solid var(--el-border-color-light);
  display: flex;
  flex-direction: column;
  transition: width 0.2s;
  overflow: hidden;
}

.brand {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 16px 18px;
  cursor: pointer;
  user-select: none;
}
.brand-name {
  font-size: 20px;
  font-weight: 800;
  letter-spacing: 0.06em;
  background: linear-gradient(120deg, #10b981, #0ea5e9);
  -webkit-background-clip: text;
  -webkit-text-fill-color: transparent;
  white-space: nowrap;
}

.app-menu {
  border-right: none;
  flex: 1;
  overflow-y: auto;
}
.app-menu :deep(.el-menu-item),
.app-menu :deep(.el-sub-menu__title) {
  margin: 2px 8px;
  border-radius: 8px;
}
.app-menu :deep(.el-sub-menu .el-menu-item) {
  margin: 2px 8px;
}
.app-menu :deep(.el-menu-item.is-active) {
  background: var(--el-color-primary-light-9);
  color: var(--el-color-primary);
  font-weight: 600;
}

.aside-footer {
  padding: 12px;
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.collapse-btn {
  align-self: center;
  color: var(--el-text-color-secondary);
}
.collapse-btn:hover {
  color: var(--el-color-primary);
}
.mission-pill {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  padding: 8px 10px;
  border-radius: 8px;
  font-size: 12px;
  font-weight: 700;
  letter-spacing: 0.1em;
  color: #059669;
  background: rgba(16, 185, 129, 0.12);
  border: 1px solid rgba(16, 185, 129, 0.3);
}
.mission-pill.idle {
  color: var(--el-text-color-secondary);
  background: transparent;
  border-color: var(--el-border-color-light);
}
.pulse-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: #10b981;
  animation: pulse 1.2s infinite;
}
.pulse-dot.idle {
  background: var(--el-text-color-secondary);
  animation: none;
}
@keyframes pulse {
  0%, 100% { opacity: 1; }
  50% { opacity: 0.3; }
}

.app-main {
  display: flex;
  flex-direction: column;
  min-width: 0;
}

.app-topbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  border-bottom: 1px solid var(--el-border-color-light);
  background: var(--el-bg-color);
}
.topbar-left {
  display: flex;
  align-items: center;
  gap: 8px;
}
.page-title {
  font-size: 15px;
  font-weight: 600;
}
.topbar-right {
  display: flex;
  align-items: center;
  gap: 12px;
}

.status-chip {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 11px;
  font-weight: 700;
  letter-spacing: 0.1em;
  padding: 3px 12px;
  border-radius: 999px;
  border: 1px solid var(--el-border-color);
}
.status-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
}
.status-running { color: #059669; border-color: rgba(16,185,129,0.4); }
.status-running .status-dot { background: #10b981; animation: pulse 1.2s infinite; }
.status-done { color: #0284c7; border-color: rgba(2,132,199,0.4); }
.status-done .status-dot { background: #0ea5e9; }
.status-fail { color: #dc2626; border-color: rgba(220,38,38,0.4); }
.status-fail .status-dot { background: #ef4444; }
.status-idle { color: var(--el-text-color-secondary); }
.status-idle .status-dot { background: var(--el-text-color-secondary); }

.user-chip {
  display: flex;
  align-items: center;
  gap: 6px;
  cursor: pointer;
  padding: 4px 10px;
  border-radius: 999px;
  border: 1px solid var(--el-border-color);
  font-size: 12.5px;
  color: var(--el-text-color-regular);
  outline: none;
}
.user-chip:hover {
  border-color: var(--el-color-primary);
  color: var(--el-color-primary);
}

.app-content {
  padding: 16px;
  overflow-y: auto;
  background: var(--el-bg-color-page);
}
</style>
