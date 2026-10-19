<template>
  <div class="dash-wrap">
    <!-- 欢迎横幅 -->
    <div class="hero">
      <div class="hero-info">
        <h1>AutoPT 控制台</h1>
        <p>授权安全测试平台 · 连续主线 · 证据驱动 · 可恢复任务</p>
      </div>
      <div class="hero-actions">
        <el-button type="primary" size="large" @click="$router.push('/mission')">
          <el-icon style="margin-right: 6px"><Rocket /></el-icon>
          进入任务控制台
        </el-button>
      </div>
    </div>

    <!-- 统计卡片 -->
    <div class="stat-row">
      <div v-for="s in statCards" :key="s.label" class="stat-card">
        <div class="stat-icon" :style="{ background: s.bg, color: s.color }">
          <el-icon :size="22"><component :is="s.icon" /></el-icon>
        </div>
        <div class="stat-info">
          <div class="stat-value">{{ s.value }}</div>
          <div class="stat-label">{{ s.label }}</div>
        </div>
      </div>
    </div>

    <div class="dash-cols">
      <!-- 任务状态 -->
      <el-card shadow="never" class="dash-card">
        <template #header>
          <div class="card-title">
            <el-icon color="#10b981"><Cpu /></el-icon>
            <span>任务状态</span>
          </div>
        </template>
        <div class="mission-box">
          <div class="mission-led" :class="ledClass">
            <span class="led-dot"></span>
            <span class="led-text">{{ ledText }}</span>
          </div>
          <div v-if="appStore.mission.target" class="mission-meta">
            <div class="mm-row"><span class="mm-label">目标</span><span class="mm-value mono">{{ appStore.mission.target }}</span></div>
            <div v-if="appStore.mission.last_error" class="mm-row"><span class="mm-label">错误</span><span class="mm-value err">{{ appStore.mission.last_error }}</span></div>
          </div>
          <div v-else class="mission-meta">
            <div class="mm-row"><span class="mm-label">提示</span><span class="mm-value">暂无运行中的任务，前往任务控制台发起新的渗透测试</span></div>
          </div>
          <el-button
            :type="appStore.mission.running ? 'danger' : 'primary'"
            class="dash-mission-btn"
            @click="$router.push('/mission')"
          >
            <el-icon style="margin-right: 6px">
              <VideoPause v-if="appStore.mission.running" /><Rocket v-else />
            </el-icon>
            {{ appStore.mission.running ? '前往控制台（可停止）' : '开始新任务' }}
          </el-button>
        </div>
      </el-card>

      <!-- 最近任务 -->
      <el-card shadow="never" class="dash-card">
        <template #header>
          <div class="card-title">
            <el-icon color="#0ea5e9"><Clock /></el-icon>
            <span>最近任务</span>
            <el-button text size="small" style="margin-left: auto" @click="$router.push('/history')">全部 ›</el-button>
          </div>
        </template>
        <el-table :data="recentTasks" size="small" v-loading="taskLoading" empty-text="暂无任务">
          <el-table-column prop="title" label="任务" min-width="160" show-overflow-tooltip />
          <el-table-column prop="target" label="目标" min-width="140" show-overflow-tooltip>
            <template #default="{ row }">
              <span class="mono">{{ row.target }}</span>
            </template>
          </el-table-column>
          <el-table-column label="状态" width="80">
            <template #default="{ row }">
              <el-tag :type="statusTag(row.status)" size="small" effect="light">{{ statusText(row.status) }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column prop="created_at" label="时间" width="150" />
        </el-table>
      </el-card>
    </div>

    <ChangelogPanel />
  </div>
</template>

<script setup>
import { ref, computed, onActivated } from 'vue'
import { overviewApi, taskApi } from '../api'
import { appStore } from '../stores/app'
import ChangelogPanel from '../components/ChangelogPanel.vue'

const stats = ref({ task_count: 0, project_count: 0, asset_count: 0, report_count: 0 })
const recentTasks = ref([])
const taskLoading = ref(false)

const statCards = computed(() => [
  { label: '任务总数', value: stats.value.task_count, icon: 'DataLine', color: '#10b981', bg: 'rgba(16,185,129,0.12)' },
  { label: '项目数', value: stats.value.project_count, icon: 'FolderOpened', color: '#0ea5e9', bg: 'rgba(14,165,233,0.12)' },
  { label: '资产数', value: stats.value.asset_count, icon: 'Coin', color: '#f59e0b', bg: 'rgba(245,158,11,0.12)' },
  { label: '报告数', value: stats.value.report_count, icon: 'Document', color: '#8b5cf6', bg: 'rgba(139,92,246,0.12)' },
])

const ledText = computed(() => {
  const m = appStore.mission
  if (m.running) return m.status === 'stopping' ? '正在停止...' : '● LIVE - 任务运行中'
  if (m.status === 'completed') return '● 最近任务已完成'
  if (m.status === 'failed') return '● 最近任务失败'
  return '○ IDLE - 空闲'
})
const ledClass = computed(() => {
  const m = appStore.mission
  if (m.running) return 'live'
  if (m.status === 'completed') return 'done'
  if (m.status === 'failed') return 'fail'
  return 'idle'
})

function statusText(s) {
  return { running: '运行中', completed: '已完成', stopped: '已停止', failed: '失败' }[s] || s
}
function statusTag(s) {
  return { running: 'success', completed: 'primary', stopped: 'warning', failed: 'danger' }[s] || 'info'
}

onActivated(async () => {
  try {
    const res = await overviewApi.get()
    stats.value = res.data
    appStore.updateMission(res.data.mission)
  } catch (e) {
    /* ignore */
  }
  taskLoading.value = true
  try {
    const res = await taskApi.list()
    recentTasks.value = res.data.slice(0, 6)
  } finally {
    taskLoading.value = false
  }
})
</script>

<style scoped>
.dash-wrap {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.hero {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 20px 24px;
  border-radius: 12px;
  background: linear-gradient(120deg, rgba(16, 185, 129, 0.1), rgba(14, 165, 233, 0.08));
  border: 1px solid var(--el-border-color-light);
}
.hero h1 {
  margin: 0;
  font-size: 22px;
}
.hero p {
  margin: 6px 0 0;
  font-size: 13px;
  color: var(--el-text-color-secondary);
}

.stat-row {
  display: grid;
  grid-template-columns: repeat(4, 1fr);
  gap: 12px;
}
.stat-card {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 14px 16px;
  background: var(--el-bg-color);
  border: 1px solid var(--el-border-color-light);
  border-radius: 10px;
}
.stat-icon {
  width: 44px;
  height: 44px;
  border-radius: 10px;
  display: flex;
  align-items: center;
  justify-content: center;
}
.stat-value {
  font-size: 22px;
  font-weight: 800;
  line-height: 1.2;
}
.stat-label {
  font-size: 12px;
  color: var(--el-text-color-secondary);
}

.dash-cols {
  display: grid;
  grid-template-columns: 1fr 2fr;
  gap: 16px;
}
@media (max-width: 1200px) {
  .dash-cols {
    grid-template-columns: 1fr;
  }
}
.dash-card {
  border-radius: 10px;
}
.card-title {
  display: flex;
  align-items: center;
  gap: 8px;
  font-weight: 700;
}

.mission-box {
  display: flex;
  flex-direction: column;
  gap: 14px;
}
.mission-led {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 8px 14px;
  border-radius: 999px;
  font-size: 13px;
  font-weight: 700;
  letter-spacing: 0.04em;
  align-self: flex-start;
}
.mission-led .led-dot {
  width: 9px;
  height: 9px;
  border-radius: 50%;
}
.mission-led.live { color: #059669; background: rgba(16, 185, 129, 0.1); border: 1px solid rgba(16, 185, 129, 0.35); }
.mission-led.live .led-dot { background: #10b981; animation: pulse 1.2s infinite; }
.mission-led.done { color: #0284c7; background: rgba(14, 165, 233, 0.1); border: 1px solid rgba(14, 165, 233, 0.35); }
.mission-led.done .led-dot { background: #0ea5e9; }
.mission-led.fail { color: #dc2626; background: rgba(220, 38, 38, 0.08); border: 1px solid rgba(220, 38, 38, 0.35); }
.mission-led.fail .led-dot { background: #ef4444; }
.mission-led.idle { color: var(--el-text-color-secondary); background: var(--el-fill-color-light); border: 1px solid var(--el-border-color-light); }
.mission-led.idle .led-dot { background: var(--el-text-color-secondary); }

.mission-meta {
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.mm-row {
  display: flex;
  gap: 10px;
  font-size: 13px;
}
.mm-label {
  color: var(--el-text-color-secondary);
  width: 40px;
  flex-shrink: 0;
}
.mm-value.err {
  color: var(--el-color-danger);
  word-break: break-all;
}
.dash-mission-btn {
  width: 100%;
}

.mono {
  font-family: 'JetBrains Mono', Consolas, monospace;
  font-size: 12px;
}

@keyframes pulse {
  0%, 100% { opacity: 1; }
  50% { opacity: 0.3; }
}
</style>
