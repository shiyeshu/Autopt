<template>
  <div class="page-wrap">
    <!-- ========== 列表视图 ========== -->
    <template v-if="!viewing">
      <div class="page-head">
        <div>
          <h2>项目管理与资产统计</h2>
          <p class="page-desc">按项目归集渗透过程中发现的 IP / 域名 / 端口 / URL / 漏洞资产</p>
        </div>
        <el-button type="primary" @click="createVisible = true">
          <el-icon style="margin-right: 4px"><Plus /></el-icon>
          新建项目
        </el-button>
      </div>

      <el-empty v-if="!loading && projects.length === 0" description="暂无项目，点击右上角新建" />

      <el-card v-else shadow="never" class="table-card">
        <div class="table-toolbar">
          <div class="toolbar-left">
            <span v-if="selectedProjects.length" class="sel-count">已选 {{ selectedProjects.length }} 个项目</span>
          </div>
          <div class="toolbar-right">
            <el-button
              size="small"
              type="danger"
              plain
              :disabled="!selectedProjects.length"
              @click="batchRemoveProjects"
            >
              <el-icon style="margin-right: 4px"><Delete /></el-icon>
              批量删除
            </el-button>
          </div>
        </div>

        <el-table
          :data="pagedProjects"
          v-loading="loading"
          size="default"
          row-class-name="clickable-row"
          @row-click="openProject"
          @selection-change="handleProjectSelChange"
        >
          <el-table-column type="selection" width="44" />
          <el-table-column label="项目名称" min-width="180">
            <template #default="{ row }">
              <div class="p-name">
                <el-icon color="#10b981"><Folder /></el-icon>
                <span>{{ row.name }}</span>
              </div>
            </template>
          </el-table-column>
          <el-table-column label="描述" min-width="170" show-overflow-tooltip>
            <template #default="{ row }">
              <span class="source-text">{{ row.description || '-' }}</span>
            </template>
          </el-table-column>
          <el-table-column label="资产统计" min-width="300">
            <template #default="{ row }">
              <div class="asset-tags">
                <el-tag
                  v-for="t in assetTypes"
                  :key="t.key"
                  :type="t.type"
                  size="small"
                  effect="light"
                  round
                >
                  {{ t.label }} {{ row.asset_counts?.[t.key] || 0 }}
                </el-tag>
                <el-tag v-if="!totalAssets(row)" size="small" type="info" effect="plain" round>暂无资产</el-tag>
              </div>
            </template>
          </el-table-column>
          <el-table-column prop="updated_at" label="更新时间" width="170" />
          <el-table-column label="操作" width="150" fixed="right">
            <template #default="{ row }">
              <el-button size="small" type="primary" plain @click.stop="openProject(row)">
                <el-icon style="margin-right: 4px"><View /></el-icon>
                查看资产
              </el-button>
              <el-button size="small" type="danger" plain @click.stop="removeProject(row)">删除</el-button>
            </template>
          </el-table-column>
        </el-table>

        <!-- 分页（项目列表） -->
        <div class="table-footer" v-if="projects.length > projPageSize">
          <span class="total-info">共 {{ projects.length }} 个项目</span>
          <el-pagination
            background
            layout="total, sizes, prev, pager, next"
            :total="projects.length"
            v-model:current-page="projPage"
            v-model:page-size="projPageSize"
            :page-sizes="[10, 20, 50]"
            @size-change="projPage = 1"
          />
        </div>
      </el-card>
    </template>

    <!-- ========== 项目资产详情（页面内展示） ========== -->
    <template v-else>
      <div class="detail-head">
        <el-button @click="backToList">
          <el-icon style="margin-right: 4px"><ArrowLeft /></el-icon>
          返回项目列表
        </el-button>
        <div class="detail-title">
          <el-icon color="#10b981" :size="20"><Folder /></el-icon>
          <span>{{ currentProject?.name }}</span>
          <el-tag size="small" type="info" effect="plain" v-if="currentProject?.description">
            {{ currentProject.description }}
          </el-tag>
        </div>
        <div class="detail-meta">
          <span>创建: {{ currentProject?.created_at }}</span>
          <span>更新: {{ currentProject?.updated_at }}</span>
          <span>共 {{ assets.length }} 条资产</span>
        </div>
      </div>

      <el-card shadow="never" class="table-card">
        <div class="table-toolbar">
          <div class="toolbar-left">
            <el-radio-group v-model="typeFilter" size="small">
              <el-radio-button value="">全部</el-radio-button>
              <el-radio-button v-for="t in assetTypes" :key="t.key" :value="t.key">
                {{ t.label }}
              </el-radio-button>
            </el-radio-group>
            <el-input
              v-model="keyword"
              placeholder="搜索资产值 / 来源"
              clearable
              style="width: 220px"
              :prefix-icon="Search"
            />
          </div>
          <div class="toolbar-right">
            <span v-if="selected.length" class="sel-count">已选 {{ selected.length }} 项</span>
            <el-button
              size="small"
              :disabled="!selected.length"
              @click="copySelected"
            >
              <el-icon style="margin-right: 4px"><CopyDocument /></el-icon>
              复制选中
            </el-button>
            <el-button
              size="small"
              type="danger"
              plain
              :disabled="!selected.length"
              @click="batchDelete"
            >
              <el-icon style="margin-right: 4px"><Delete /></el-icon>
              批量删除
            </el-button>
          </div>
        </div>

        <el-table
          :data="pagedAssets"
          v-loading="assetLoading"
          empty-text="该分类暂无资产"
          size="default"
          @selection-change="onSelectionChange"
        >
          <el-table-column type="selection" width="44" />
          <el-table-column label="类型" width="100">
            <template #default="{ row }">
              <el-tag :type="typeOf(row.asset_type).type" size="small" effect="light">
                {{ typeOf(row.asset_type).label }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column label="资产值" min-width="220">
            <template #default="{ row }">
              <span class="mono asset-value" :class="{ vuln: row.asset_type === 'vuln' }">
                {{ row.value }}
              </span>
            </template>
          </el-table-column>
          <el-table-column label="来源" min-width="120" show-overflow-tooltip>
            <template #default="{ row }">
              <span class="source-text">{{ row.source || '-' }}</span>
            </template>
          </el-table-column>
          <el-table-column label="任务" min-width="90">
            <template #default="{ row }">
              <span v-if="row.task_id" class="task-id">#{{ row.task_id }}</span>
              <span v-else class="muted">-</span>
            </template>
          </el-table-column>
          <el-table-column prop="created_at" label="发现时间" width="170" />
          <el-table-column label="操作" width="90" fixed="right">
            <template #default="{ row }">
              <el-button text type="danger" size="small" @click="removeAsset(row)">
                <el-icon><Delete /></el-icon>
                删除
              </el-button>
            </template>
          </el-table-column>
        </el-table>

        <!-- 分页（资产数据分页展示） -->
        <div class="table-footer" v-if="filteredAssets.length > 0">
          <span class="total-info">共 {{ filteredAssets.length }} 条资产</span>
          <el-pagination
            background
            layout="prev, pager, next, sizes"
            :total="filteredAssets.length"
            v-model:current-page="page"
            v-model:page-size="pageSize"
            :page-sizes="[10, 20, 50, 100]"
            @size-change="page = 1"
          />
        </div>
      </el-card>
    </template>

    <!-- 新建项目 -->
    <el-dialog v-model="createVisible" title="创建新项目" width="420px">
      <el-form label-position="top">
        <el-form-item label="项目名称" required>
          <el-input v-model="newName" placeholder="例如: 内网渗透-2026" />
        </el-form-item>
        <el-form-item label="描述（可选）">
          <el-input v-model="newDesc" type="textarea" :rows="2" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="createVisible = false">取消</el-button>
        <el-button type="primary" :disabled="!newName.trim()" @click="doCreate">创建</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { ref, computed, onActivated, watch } from 'vue'
import { Search, CopyDocument } from '@element-plus/icons-vue'
import { projectApi } from '../api'

const projects = ref([])
const loading = ref(false)

const assetTypes = [
  { key: 'domain', label: '域名', type: 'primary' },
  { key: 'ip', label: 'IP', type: 'success' },
  { key: 'port', label: '端口', type: 'warning' },
  { key: 'url', label: 'URL', type: 'info' },
]

function typeOf(key) {
  return assetTypes.find((t) => t.key === key) || { label: key, type: 'info' }
}

const createVisible = ref(false)
const newName = ref('')
const newDesc = ref('')

// 详情视图状态
const viewing = ref(false)
const currentProject = ref(null)
const assets = ref([])
const assetLoading = ref(false)
const typeFilter = ref('')
const keyword = ref('')

function totalAssets(p) {
  return Object.values(p.asset_counts || {}).reduce((a, b) => a + b, 0)
}

const filteredAssets = computed(() => {
  let list = assets.value
  if (typeFilter.value) {
    list = list.filter((a) => a.asset_type === typeFilter.value)
  }
  if (keyword.value.trim()) {
    const kw = keyword.value.trim().toLowerCase()
    list = list.filter(
      (a) =>
        String(a.value).toLowerCase().includes(kw) ||
        String(a.source || '').toLowerCase().includes(kw)
    )
  }
  return list
})

// ---------- 项目列表分页 ----------
const projPage = ref(1)
const projPageSize = ref(20)

const pagedProjects = computed(() => {
  const start = (projPage.value - 1) * projPageSize.value
  return projects.value.slice(start, start + projPageSize.value)
})

// ---------- 项目多选 + 批量删除 ----------
const selectedProjects = ref([])

function handleProjectSelChange(rows) {
  selectedProjects.value = rows
}

async function batchRemoveProjects() {
  if (!selectedProjects.value.length) return
  try {
    await ElMessageBox.confirm(
      `确定删除选中的 ${selectedProjects.value.length} 个项目？其任务与资产将一并删除。`,
      '批量删除项目',
      { type: 'warning', confirmButtonText: '删除', cancelButtonText: '取消' }
    )
    await projectApi.batchRemove(selectedProjects.value.map((p) => p.id))
    ElMessage.success('已删除所选项目')
    selectedProjects.value = []
    await load()
  } catch (e) {
    /* 取消或失败 */
  }
}

// ---------- 资产分页 ----------
const page = ref(1)
const pageSize = ref(20)

const pagedAssets = computed(() => {
  const start = (page.value - 1) * pageSize.value
  return filteredAssets.value.slice(start, start + pageSize.value)
})

watch(
  () => [typeFilter.value, keyword.value],
  () => {
    page.value = 1
  }
)

// ---------- 多选 ----------
const selected = ref([])

function onSelectionChange(rows) {
  selected.value = rows
}

async function batchDelete() {
  if (!selected.value.length) return
  try {
    await ElMessageBox.confirm(
      `确定删除选中的 ${selected.value.length} 条资产？`,
      '批量删除资产',
      { type: 'warning', confirmButtonText: '删除', cancelButtonText: '取消' }
    )
    for (const a of selected.value) {
      await projectApi.deleteAsset(a.id)
    }
    assets.value = assets.value.filter(
      (x) => !selected.value.some((s) => s.id === x.id)
    )
    selected.value = []
    ElMessage.success('已删除所选资产')
  } catch (e) {
    /* 取消或失败 */
  }
}

async function copySelected() {
  if (!selected.value.length) return
  const text = selected.value
    .map((a) => `${typeOf(a.asset_type).label}: ${a.value}`)
    .join('\n')
  try {
    await navigator.clipboard.writeText(text)
    ElMessage.success(`已复制 ${selected.value.length} 条资产到剪贴板`)
  } catch (e) {
    ElMessage.warning('复制失败，请手动选择复制')
  }
}

async function load() {
  loading.value = true
  try {
    const res = await projectApi.list()
    projects.value = res.data
    // 删除/刷新后修正页码（防止停留在空页）
    const maxPage = Math.max(1, Math.ceil(projects.value.length / projPageSize.value))
    if (projPage.value > maxPage) projPage.value = maxPage
  } finally {
    loading.value = false
  }
}

async function doCreate() {
  const name = newName.value.trim()
  if (!name) return
  try {
    await projectApi.create(name, newDesc.value.trim())
    ElMessage.success('项目已创建')
    createVisible.value = false
    newName.value = ''
    newDesc.value = ''
    await load()
  } catch (e) {
    /* 拦截器已提示 */
  }
}

async function removeProject(p) {
  try {
    await ElMessageBox.confirm(`确定删除项目「${p.name}」？其任务与资产将一并删除。`, '删除项目', {
      type: 'warning',
      confirmButtonText: '删除',
      cancelButtonText: '取消',
    })
    await projectApi.remove(p.id)
    ElMessage.warning('项目已删除')
    await load()
  } catch (e) {
    /* 取消 */
  }
}

// 进入项目详情（页面内，非弹窗）
async function openProject(p) {
  currentProject.value = p
  assets.value = []
  typeFilter.value = ''
  keyword.value = ''
  viewing.value = true
  assetLoading.value = true
  try {
    const res = await projectApi.assets(p.id)
    assets.value = res.data
  } catch (e) {
    /* ignore */
  } finally {
    assetLoading.value = false
  }
}

function backToList() {
  viewing.value = false
  currentProject.value = null
  assets.value = []
}

async function removeAsset(a) {
  try {
    await projectApi.deleteAsset(a.id)
    assets.value = assets.value.filter((x) => x.id !== a.id)
    ElMessage.success('资产已删除')
  } catch (e) {
    /* ignore */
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

.project-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(300px, 1fr));
  gap: 14px;
}
.project-card {
  border-radius: 10px;
  cursor: pointer;
  transition: transform 0.15s, box-shadow 0.15s;
}
.project-card:hover {
  transform: translateY(-2px);
}
.pc-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 12px;
}
.pc-name {
  display: flex;
  align-items: center;
  gap: 8px;
  font-weight: 700;
  font-size: 15px;
}
.pc-time {
  font-size: 11px;
  color: var(--el-text-color-secondary);
}
.asset-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  min-height: 26px;
}
.pc-actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
  margin-top: 14px;
  padding-top: 12px;
  border-top: 1px solid var(--el-border-color-lighter);
}

/* 详情视图 */
.detail-head {
  display: flex;
  align-items: center;
  gap: 16px;
  flex-wrap: wrap;
}
.detail-title {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 18px;
  font-weight: 800;
}
.detail-meta {
  display: flex;
  gap: 16px;
  font-size: 12px;
  color: var(--el-text-color-secondary);
  margin-left: auto;
}
@media (max-width: 900px) {
  .detail-meta {
    margin-left: 0;
  }
}

.table-card {
  border-radius: 10px;
}
.table-footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-top: 14px;
  padding-top: 12px;
  border-top: 1px solid var(--el-border-color-lighter);
}
.total-info {
  font-size: 12px;
  color: var(--el-text-color-secondary);
}
.table-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 14px;
  flex-wrap: wrap;
}
.toolbar-left {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}
.toolbar-right {
  display: flex;
  align-items: center;
  gap: 8px;
}
.sel-count {
  font-size: 12px;
  color: var(--el-color-primary);
  font-weight: 600;
}
.clickable-row {
  cursor: pointer;
}
.p-name {
  display: flex;
  align-items: center;
  gap: 6px;
  font-weight: 600;
}
.p-name span {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.mono {
  font-family: 'JetBrains Mono', Consolas, monospace;
  font-size: 12.5px;
}
.asset-value {
  word-break: break-all;
}
.asset-value.vuln {
  color: var(--el-color-danger);
  font-weight: 700;
}
.source-text {
  font-size: 12px;
  color: var(--el-text-color-regular);
}
.task-id {
  font-size: 12px;
  color: var(--el-text-color-secondary);
  font-family: 'JetBrains Mono', Consolas, monospace;
}
.muted {
  color: var(--el-text-color-secondary);
}
</style>
