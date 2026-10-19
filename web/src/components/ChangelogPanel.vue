<template>
  <el-card shadow="never" class="changelog-card">
    <template #header>
      <div class="changelog-head">
        <div class="card-title">
          <el-icon color="#8b5cf6"><Clock /></el-icon>
          <span>更新日志</span>
          <el-tag size="small" type="warning" effect="light">持续开发中</el-tag>
        </div>
        <span class="head-note">最近版本摘要 · 完整记录见 CHANGELOG.md</span>
      </div>
    </template>

    <div class="development-note">
      <el-icon><InfoFilled /></el-icon>
      <span>AutoPT 仍在快速演进，接口、界面和数据迁移可能调整。升级前请备份 <code>data/</code> 并阅读发布说明。</span>
    </div>

    <div class="release-list">
      <article v-for="release in releases" :key="release.version" class="release-item">
        <div class="release-mark" :class="{ current: release.current }"></div>
        <div class="release-body">
          <div class="release-title-row">
            <span class="release-version">v{{ release.version }}</span>
            <span v-if="release.current" class="current-badge">当前基线</span>
            <span class="release-title">{{ release.title }}</span>
          </div>
          <ul>
            <li v-for="item in release.items" :key="item">{{ item }}</li>
          </ul>
        </div>
      </article>
    </div>
  </el-card>
</template>

<script setup>
import { Clock, InfoFilled } from '@element-plus/icons-vue'

const releases = [
  {
    version: '2.1.5',
    title: '结构化收尾与报告体验',
    current: true,
    items: [
      '新增 complete_unit 结构化收尾，支持继续、改向、停止和报告。',
      '新增异步审查视图，并优化主线过程分段展示。',
      '报告中心支持搜索、跨页选择、视图切换和移动端布局。',
    ],
  },
  {
    version: '2.1.4',
    title: '业务探索与提前收尾检查',
    items: [
      '增加业务探索线索，防止仅凭静态页面提前结束。',
      '报告按 HTTP 状态分组，并区分已确认、待验证和诊断。',
    ],
  },
  {
    version: '2.1.3',
    title: '预算语义修正',
    items: [
      '取消默认累计 Token、请求和工具限制。',
      '修正手动预算停止与测试单元误停止。',
    ],
  },
  {
    version: '2.1.0',
    title: '连续主线基线',
    items: [
      '连续主线成为默认任务入口，旧五角色图保留为兼容模式。',
      '引入任务契约、工具能力目录、结构化动作与证据。',
      '引入自动报告、REST v1、MCP 和 API Key 鉴权。',
    ],
  },
]
</script>

<style scoped>
.changelog-card {
  border-radius: 10px;
}

.changelog-head,
.card-title {
  display: flex;
  align-items: center;
  gap: 8px;
}

.changelog-head {
  justify-content: space-between;
  gap: 16px;
}

.card-title {
  font-weight: 700;
}

.head-note {
  color: var(--el-text-color-secondary);
  font-size: 12px;
}

.development-note {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  padding: 10px 12px;
  margin-bottom: 18px;
  border: 1px solid rgba(245, 158, 11, 0.24);
  border-radius: 8px;
  background: rgba(245, 158, 11, 0.07);
  color: var(--el-text-color-regular);
  font-size: 13px;
  line-height: 1.6;
}

.development-note .el-icon {
  margin-top: 2px;
  color: #d97706;
  flex-shrink: 0;
}

.development-note code {
  padding: 1px 4px;
  border-radius: 4px;
  background: var(--el-fill-color);
  font-family: 'JetBrains Mono', Consolas, monospace;
}

.release-list {
  display: flex;
  flex-direction: column;
}

.release-item {
  position: relative;
  display: flex;
  gap: 14px;
  padding: 0 0 22px;
}

.release-item:last-child {
  padding-bottom: 0;
}

.release-item:not(:last-child)::before {
  position: absolute;
  top: 15px;
  bottom: -2px;
  left: 5px;
  width: 1px;
  background: var(--el-border-color-light);
  content: '';
}

.release-mark {
  position: relative;
  z-index: 1;
  width: 11px;
  height: 11px;
  margin-top: 5px;
  border: 2px solid var(--el-border-color);
  border-radius: 50%;
  background: var(--el-bg-color);
  flex-shrink: 0;
}

.release-mark.current {
  border-color: #10b981;
  background: #10b981;
  box-shadow: 0 0 0 4px rgba(16, 185, 129, 0.12);
}

.release-body {
  min-width: 0;
}

.release-title-row {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.release-version {
  font-size: 15px;
  font-weight: 800;
  font-variant-numeric: tabular-nums;
}

.current-badge {
  padding: 1px 7px;
  border-radius: 999px;
  background: rgba(16, 185, 129, 0.12);
  color: #059669;
  font-size: 11px;
  font-weight: 700;
}

.release-title {
  color: var(--el-text-color-secondary);
  font-size: 12px;
}

.release-body ul {
  margin: 8px 0 0;
  padding-left: 18px;
  color: var(--el-text-color-regular);
  font-size: 13px;
  line-height: 1.75;
}

@media (max-width: 700px) {
  .changelog-head {
    align-items: flex-start;
    flex-direction: column;
    gap: 4px;
  }
}
</style>
