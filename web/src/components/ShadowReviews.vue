<template>
  <section class="reviews-view">
    <header class="reviews-heading">
      <div><h3>异步审查</h3><span class="reviews-meta">{{ reviews.length }} 次记录 · {{ completedCount }} 次完成</span></div>
      <el-button :icon="Refresh" text :loading="refreshing" aria-label="刷新审查" @click="refresh">刷新</el-button>
    </header>
    <el-empty v-if="!reviews.length" description="暂无异步审查记录" :image-size="72" />
    <article v-for="review in reviews" :key="review.review_id" class="review-entry">
      <header class="review-header">
        <span class="review-status" :data-state="review.status"><i></i>{{ statusLabel(review.status) }}</span>
        <time>{{ review.created_at }}</time>
        <span v-if="review.output?.items?.length" class="reviews-meta">{{ review.output.items.length }} 条建议</span>
      </header>
      <p v-if="review.output?.reason || review.output?.error" class="review-message" :class="{ failure: review.status === 'failed' }">{{ reasonLabel(review.output) }}</p>
      <p v-else-if="review.status === 'queued' || review.status === 'running'" class="review-message">{{ review.status === 'queued' ? '等待后台审查' : '正在评估当前证据与测试方向' }}</p>
      <p v-else-if="review.status === 'completed' && !review.output?.items?.length" class="review-message">本次审查没有新增建议。</p>
      <ol v-if="review.output?.items?.length" class="review-suggestions" :class="{ expired: review.status === 'expired' }">
        <li v-for="(item, index) in review.output.items" :key="index" class="review-suggestion">
          <div class="suggestion-heading"><span class="suggestion-number">{{ index + 1 }}</span><span :class="{ covered: item.covered }">{{ review.status === 'expired' ? '历史建议' : item.covered ? '主线已覆盖' : '待主线评估' }}</span><span v-if="impactLabel(item.impact)" class="suggestion-impact">关注程度：{{ impactLabel(item.impact) }}</span></div>
          <div class="suggestion-claim review-markdown" v-html="renderText(item.claim)"></div>
          <div v-if="item.suggested_check?.intent" class="suggestion-check"><span>建议验证</span><div class="review-markdown" v-html="renderText(item.suggested_check.intent)"></div></div>
        </li>
      </ol>
      <details class="review-details"><summary>审查详情</summary><dl><dt>记录</dt><dd>{{ review.review_id }}</dd><dt>证据区间</dt><dd>{{ review.from_cursor }} – {{ review.to_cursor }}</dd></dl></details>
    </article>
  </section>
</template>

<script setup>
import { computed, ref } from 'vue'
import { Refresh } from '@element-plus/icons-vue'
import { marked } from 'marked'
import DOMPurify from 'dompurify'
const props = defineProps({ reviews: { type: Array, default: () => [] }, refresh: { type: Function, required: true } })
const refreshing = ref(false)
const completedCount = computed(() => props.reviews.filter(review => review.status === 'completed').length)
const statusLabel = status => ({ queued: '排队中', running: '审查中', completed: '已完成', failed: '失败', expired: '已过期' }[status] || status)
const impactLabel = impact => ({ critical: '紧急', high: '高', medium: '中', low: '低', informational: '提示', info: '提示' }[impact] || '')
const reasonLabel = output => ({ shadow_budget_exhausted: '异步审查达到所设置的 Token 上限，主线任务不受影响。', snapshot_stale: '主线已推进，此快照已过期。' }[output?.reason] || output?.error || output?.reason)
const renderText = value => DOMPurify.sanitize(marked.parse(String(value || ''), { gfm: true, breaks: true }))
async function refresh() {
  refreshing.value = true
  try { await props.refresh() } finally { refreshing.value = false }
}
</script>

<style scoped>
.reviews-view { padding: 20px 8px; overflow-wrap: anywhere; }
.reviews-heading, .review-header, .suggestion-heading { display: flex; align-items: center; flex-wrap: wrap; gap: 12px; }
.reviews-heading { justify-content: space-between; padding-bottom: 20px; }
h3 { margin: 0 0 6px; font-size: 16px; }
.reviews-meta, time, .suggestion-impact { font-size: 12px; color: var(--el-text-color-secondary); }
.review-entry { padding: 20px 0; border-top: 1px solid var(--el-border-color-light); }
.review-header { margin-bottom: 16px; }
.review-status { display: inline-flex; align-items: center; gap: 6px; font-size: 13px; font-weight: 600; }
.review-status i { width: 7px; height: 7px; background: currentColor; border-radius: 50%; }
.review-status[data-state="completed"] { color: var(--el-color-success); }
.review-status[data-state="failed"] { color: var(--el-color-danger); }
.review-status[data-state="running"], .review-status[data-state="queued"] { color: var(--el-color-primary); }
.review-status[data-state="expired"] { color: var(--el-text-color-secondary); }
.review-message { font-size: 13px; line-height: 1.7; margin: 0 0 14px; color: var(--el-text-color-secondary); }
.review-message.failure { color: var(--el-color-danger); }
.review-suggestions { list-style: none; padding: 0; margin: 0; }
.review-suggestion { padding: 0 0 0 16px; margin: 20px 0; border-left: 2px solid var(--el-border-color); }
.suggestion-heading { gap: 8px; font-size: 12px; color: var(--el-color-primary); }
.suggestion-number { color: var(--el-text-color-secondary); font-variant-numeric: tabular-nums; }
.covered { color: var(--el-color-success); }
.suggestion-impact { margin-left: auto; }
.suggestion-claim { font-size: 14px; line-height: 1.8; margin: 10px 0; color: var(--el-text-color-primary); }
.suggestion-check { font-size: 13px; line-height: 1.7; color: var(--el-text-color-secondary); }
.suggestion-check > span { font-weight: 600; }
.review-markdown :deep(p) { margin: 6px 0; }
.review-markdown :deep(ul), .review-markdown :deep(ol) { padding-left: 20px; margin: 8px 0; }
.review-markdown :deep(code) { background: var(--el-fill-color); padding: 1px 4px; border-radius: 3px; font-size: 12px; overflow-wrap: anywhere; }
.review-markdown :deep(pre) { padding: 10px; background: var(--el-fill-color); overflow-x: auto; border-radius: 4px; }
.review-markdown :deep(pre code) { padding: 0; }
.review-markdown :deep(table) { display: block; max-width: 100%; overflow-x: auto; border-collapse: collapse; }
.review-markdown :deep(th), .review-markdown :deep(td) { padding: 6px 10px; border: 1px solid var(--el-border-color); }
.review-markdown :deep(h1), .review-markdown :deep(h2), .review-markdown :deep(h3), .review-markdown :deep(h4) { font-size: 14px; margin: 10px 0; }
.review-markdown :deep(a) { color: var(--el-color-primary); }
.expired { opacity: 0.65; }
.review-details { font-size: 12px; color: var(--el-text-color-secondary); margin-top: 14px; }
.review-details summary { cursor: pointer; width: fit-content; }
dl { display: grid; grid-template-columns: 64px minmax(0, 1fr); gap: 8px; margin: 12px 0 0; }
dd { margin: 0; font-family: monospace; }
@media (max-width: 600px) { .reviews-view { padding: 14px 0; } .suggestion-impact { margin-left: 0; } }
</style>
