<template>
  <div class="page-wrap">
    <div class="page-head">
      <div>
        <h2>报告中心</h2>
        <p class="page-desc">所有生成的测试报告统一存放于此（reports 目录）</p>
      </div>
      <div class="head-actions">
        <!-- CVE 漏洞查询（神龙漏洞库 + 阿里云 AVD） -->
        <div class="cve-search">
          <el-input
            v-model="cveQuery"
            placeholder="查询 CVE，如 CVE-2024-3094"
            clearable
            style="width: 230px"
            @keyup.enter="searchCve"
          />
          <el-button @click="searchCve">
            <el-icon style="margin-right: 4px"><Search /></el-icon>
            查询漏洞
          </el-button>
        </div>
        <el-button type="primary" plain @click="openAssistant">
          <el-icon style="margin-right: 4px"><MagicStick /></el-icon>
          报告助手
        </el-button>
        <el-button @click="load">
          <el-icon style="margin-right: 4px"><Refresh /></el-icon>
          刷新
        </el-button>
      </div>
    </div>

    <el-empty v-if="!loading && reports.length === 0" description="暂无报告，任务完成后自动生成" />

    <div class="table-toolbar">
      <el-button type="danger" plain :disabled="!selected.length" @click="batchRemove">
        <el-icon style="margin-right: 4px"><Delete /></el-icon>
        批量删除
      </el-button>
    </div>

    <div class="report-grid">
      <el-card v-for="r in paged" :key="r.group" shadow="hover" class="report-card">
        <div class="rc-head">
          <el-checkbox :model-value="isSelected(r)" @change="(v) => toggleSelect(r, v)" />
          <div class="rc-icon"><el-icon :size="26" color="#f59e0b"><Document /></el-icon></div>
          <div class="rc-info">
            <div class="rc-target">{{ r.target || r.group }}</div>
            <div class="rc-time">{{ r.time }} · {{ r.files.length }} 个格式</div>
          </div>
        </div>

        <div class="rc-badges">
          <el-tag v-if="r.md" type="primary" size="small" effect="light">
            <el-icon style="margin-right: 3px"><Document /></el-icon>Markdown
          </el-tag>
          <el-tag v-if="r.html" type="danger" size="small" effect="light">
            <el-icon style="margin-right: 3px"><DataAnalysis /></el-icon>HTML
          </el-tag>
          <span v-for="f in r.files" :key="f.name" class="rc-size">{{ f.name }} ({{ fmtSize(f.size) }})</span>
        </div>

        <div class="rc-actions">
          <el-button v-if="r.html" size="small" @click="previewReport(r)">预览</el-button>
          <!-- 导出（选择下载时才生成） -->
          <el-dropdown @command="(cmd) => exportReport(r, cmd)">
            <el-button size="small" type="primary" plain>
              导出
              <el-icon style="margin-left: 3px"><ArrowDown /></el-icon>
            </el-button>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item command="md" :disabled="!r.md">Markdown</el-dropdown-item>
                <el-dropdown-item command="html" :disabled="!r.html">HTML</el-dropdown-item>
                <el-dropdown-item command="txt" :disabled="!r.md">TXT 纯文本</el-dropdown-item>
                <el-dropdown-item command="pdf" :disabled="!r.html">PDF（直接生成）</el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
          <el-button size="small" type="danger" plain @click="removeGroup(r)">删除</el-button>
        </div>
      </el-card>
    </div>

    <div class="pager-row">
      <el-pagination
        v-if="filtered.length > pageSize"
        v-model:current-page="page"
        v-model:page-size="pageSize"
        :total="filtered.length"
        :page-sizes="[10, 20, 50]"
        layout="total, sizes, prev, pager, next"
        background
      />
    </div>

    <!-- CVE 漏洞详情 -->
    <el-dialog v-model="cveVisible" :title="cveInfo?.cve || '漏洞详情'" width="640px">
      <div v-if="cveInfo" class="cve-detail">
        <div class="cve-title">{{ cveInfo.title }}</div>
        <div class="cve-meta">
          <el-tag v-if="cveInfo.state" size="small" type="info" effect="plain">{{ cveInfo.state }}</el-tag>
          <span v-if="cveInfo.cvss_vector" class="cve-cvss">CVSS: {{ cveInfo.cvss_vector }}</span>
          <span v-if="cveInfo.cwe" class="cve-cwe">{{ cveInfo.cwe }}</span>
          <span v-if="cveInfo.published_at" class="cve-time">发布: {{ cveInfo.published_at }}</span>
          <span v-if="cveInfo.pocs_count" class="cve-pocs">PoC ×{{ cveInfo.pocs_count }}</span>
        </div>
        <p class="cve-desc">{{ cveInfo.desc }}</p>
        <div class="cve-links">
          <el-link type="primary" :href="cveInfo.avd_url" target="_blank">阿里云 AVD 详情 ↗</el-link>
          <el-link type="primary" :href="cveInfo.shenlong_url" target="_blank">神龙漏洞库详情 ↗</el-link>
        </div>
      </div>
    </el-dialog>

    <!-- 报告预览 -->
    <el-dialog v-model="previewVisible" :title="previewTitle" width="80%" top="4vh">
      <div class="preview-frame">
        <iframe
          v-if="previewHtml"
          :src="previewUrl"
          class="preview-iframe"
        ></iframe>
        <pre v-else class="preview-md">{{ previewText }}</pre>
      </div>
    </el-dialog>

    <!-- 报告助手：按场景生成专项报告 -->
    <el-dialog v-model="assistantVisible" title="报告助手 - 生成专项报告" width="560px">
      <el-alert
        type="info"
        :closable="false"
        title="基于任务的完整上下文（资产/轮次记录/需求），结合所选场景倾向，生成用于 SRC 提交、企业汇报、攻防复盘等专项用途的 Markdown 报告"
        style="margin-bottom: 16px"
      />
      <el-form label-position="top">
        <el-form-item label="选择任务" required>
          <el-select v-model="assistantTaskId" placeholder="选择已完成的任务" filterable style="width: 100%">
            <el-option
              v-for="t in taskOptions"
              :key="t.id"
              :label="`#${t.id} ${t.title} (${t.target})`"
              :value="t.id"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="报告倾向场景（来自任务场景，SRC/企业/攻防等）">
          <el-select v-model="assistantSceneId" placeholder="默认（通用渗透测试报告）" clearable style="width: 100%">
            <el-option
              v-for="s in scenes"
              :key="s.id"
              :label="`${s.name}${s.description ? ' - ' + s.description : ''}`"
              :value="s.id"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="补充说明（可选，如平台要求/关注重点）">
          <el-input v-model="assistantNotes" type="textarea" :rows="3" placeholder="例如: 需附完整复现步骤与漏洞危害评级" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="assistantVisible = false">取消</el-button>
        <el-button type="primary" :loading="assistantLoading" :disabled="!assistantTaskId" @click="runAssistant">
          生成专项报告
        </el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { ref, computed, watch, onActivated } from 'vue'
import { reportApi, vulnApi, taskApi, sceneApi } from '../api'

const reports = ref([])
const loading = ref(false)

// 分页
const page = ref(1)
const pageSize = ref(20)
const filtered = computed(() => reports.value)
const paged = computed(() => {
  const start = (page.value - 1) * pageSize.value
  return filtered.value.slice(start, start + pageSize.value)
})
function clampPage() {
  const maxPage = Math.max(1, Math.ceil(filtered.value.length / pageSize.value))
  if (page.value > maxPage) page.value = maxPage
}
watch(filtered, clampPage)

// 批量删除（按报告组，收集所有选中组的文件 name 列表）
const selected = ref([])
function isSelected(r) {
  return selected.value.includes(r)
}
function toggleSelect(r, checked) {
  if (checked) {
    if (!selected.value.includes(r)) selected.value.push(r)
  } else {
    selected.value = selected.value.filter((x) => x !== r)
  }
}
async function batchRemove() {
  if (!selected.value.length) return
  await ElMessageBox.confirm(`确定删除选中的 ${selected.value.length} 个报告组？`, '批量删除', {
    type: 'warning',
  })
  const names = selected.value.flatMap((r) => r.files.map((f) => f.name))
  await reportApi.remove(names)
  ElMessage.success('已删除')
  selected.value = []
  await load()
}

const previewVisible = ref(false)
const previewTitle = ref('')
const previewHtml = ref(false)
const previewUrl = ref('')
const previewText = ref('')

// CVE 查询
const cveQuery = ref('')
const cveVisible = ref(false)
const cveInfo = ref(null)
const cveLoading = ref(false)

// 报告助手
const assistantVisible = ref(false)
const assistantLoading = ref(false)
const assistantTaskId = ref(null)
const assistantSceneId = ref(null)
const assistantNotes = ref('')
const taskOptions = ref([])
const scenes = ref([])

async function openAssistant() {
  assistantVisible.value = true
  assistantTaskId.value = null
  assistantSceneId.value = null
  assistantNotes.value = ''
  try {
    const [t, s] = await Promise.all([taskApi.list(), sceneApi.list()])
    taskOptions.value = t.data || []
    scenes.value = s.data || []
  } catch (e) {
    /* 拦截器已提示 */
  }
}

async function runAssistant() {
  if (!assistantTaskId.value) return
  assistantLoading.value = true
  try {
    const res = await reportApi.assistant(
      assistantTaskId.value,
      assistantSceneId.value,
      assistantNotes.value.trim()
    )
    ElMessage.success(`专项报告已生成（场景: ${res.data.scene || '通用'}）`)
    assistantVisible.value = false
    await load()
  } catch (e) {
    /* 拦截器已提示 */
  } finally {
    assistantLoading.value = false
  }
}

async function searchCve() {
  const cve = cveQuery.value.trim()
  if (!cve) {
    ElMessage.warning('请输入 CVE 编号，如 CVE-2024-3094')
    return
  }
  cveLoading.value = true
  try {
    const res = await vulnApi.lookup(cve)
    cveInfo.value = res.data
    cveVisible.value = true
  } catch (e) {
    cveInfo.value = null
    // 拦截器已提示（404/网络错误）
  } finally {
    cveLoading.value = false
  }
}

// 导出（选择格式时才生成）
function exportReport(r, cmd) {
  if (cmd === 'md' && r.md) {
    window.open(reportApi.fileUrl(r.md, true), '_blank')
  } else if (cmd === 'html' && r.html) {
    window.open(reportApi.fileUrl(r.html, true), '_blank')
  } else if (cmd === 'txt' && r.md) {
    window.open(reportApi.exportUrl(r.md, 'txt'), '_blank')
  } else if (cmd === 'pdf' && r.html) {
    // 直接生成并下载 PDF 文件（服务端无头浏览器渲染）
    window.open(reportApi.exportUrl(r.html, 'pdf'), '_blank')
  }
}

function fmtSize(n) {
  if (n < 1024) return n + ' B'
  if (n < 1024 * 1024) return (n / 1024).toFixed(1) + ' KB'
  return (n / 1024 / 1024).toFixed(2) + ' MB'
}

async function load() {
  loading.value = true
  try {
    const res = await reportApi.list()
    reports.value = res.data
  } finally {
    loading.value = false
  }
}

function download(name) {
  window.open(reportApi.fileUrl(name, true), '_blank')
}

async function previewReport(r) {
  previewTitle.value = `${r.target || r.group} - ${r.html}`
  if (r.html) {
    previewHtml.value = true
    previewUrl.value = reportApi.fileUrl(r.html)
  } else if (r.md) {
    previewHtml.value = false
    try {
      const res = await fetch(reportApi.fileUrl(r.md))
      previewText.value = await res.text()
    } catch (e) {
      previewText.value = '预览失败'
    }
  }
  previewVisible.value = true
}

async function removeGroup(r) {
  try {
    await ElMessageBox.confirm(`确定删除该任务报告（${r.files.length} 个文件）？`, '删除报告', {
      type: 'warning',
      confirmButtonText: '删除',
      cancelButtonText: '取消',
    })
    await reportApi.remove(r.files.map((f) => f.name))
    ElMessage.warning('报告已删除')
    await load()
  } catch (e) {
    /* 取消 */
  }
}

onActivated(load)
</script>

<style scoped>
.page-wrap {
  display: flex;
  flex-direction: column;
  gap: 16px;
}
.page-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
}
.page-head h2 {
  margin: 0;
  font-size: 20px;
}
.page-desc {
  margin: 4px 0 0;
  font-size: 13px;
  color: var(--el-text-color-secondary);
}

.table-toolbar {
  display: flex;
  align-items: center;
  justify-content: flex-start;
  margin-bottom: 12px;
}
.pager-row {
  display: flex;
  justify-content: flex-end;
  margin-top: 12px;
}
.report-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(340px, 1fr));
  gap: 14px;
}
.report-card {
  border-radius: 10px;
}
.rc-head {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-bottom: 12px;
}
.rc-icon {
  width: 44px;
  height: 44px;
  border-radius: 10px;
  background: rgba(245, 158, 11, 0.12);
  display: flex;
  align-items: center;
  justify-content: center;
}
.rc-target {
  font-weight: 700;
  font-size: 15px;
  word-break: break-all;
}
.rc-time {
  font-size: 11px;
  color: var(--el-text-color-secondary);
  margin-top: 2px;
}
.rc-badges {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  min-height: 26px;
}
.rc-size {
  font-size: 11px;
  color: var(--el-text-color-secondary);
}
.rc-actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
  margin-top: 14px;
  padding-top: 12px;
  border-top: 1px solid var(--el-border-color-lighter);
}

/* 头部工具区 + CVE 查询 */
.head-actions {
  display: flex;
  align-items: center;
  gap: 10px;
}
.cve-search {
  display: flex;
  gap: 8px;
}
.cve-detail {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.cve-title {
  font-size: 16px;
  font-weight: 700;
}
.cve-meta {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
}
.cve-cvss,
.cve-cwe,
.cve-time,
.cve-pocs {
  font-size: 12px;
  color: var(--el-text-color-secondary);
  font-family: 'JetBrains Mono', Consolas, monospace;
}
.cve-desc {
  font-size: 13.5px;
  line-height: 1.8;
  color: var(--el-text-color-regular);
}
.cve-links {
  display: flex;
  gap: 18px;
  padding-top: 8px;
  border-top: 1px solid var(--el-border-color-lighter);
}

.preview-frame {
  height: 70vh;
}
.preview-iframe {
  width: 100%;
  height: 100%;
  border: 1px solid var(--el-border-color-light);
  border-radius: 8px;
  background: white;
}
.preview-md {
  height: 100%;
  overflow-y: auto;
  white-space: pre-wrap;
  word-break: break-word;
  font-family: 'JetBrains Mono', Consolas, monospace;
  font-size: 12.5px;
  padding: 16px;
  border: 1px solid var(--el-border-color-light);
  border-radius: 8px;
  background: var(--el-fill-color-light);
}
</style>
