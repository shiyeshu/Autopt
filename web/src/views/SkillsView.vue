<template>
  <div class="page-wrap">
    <div class="page-head">
      <div>
        <h2>Skill 技能管理</h2>
        <p class="page-desc">
          Claude 公开目录格式：skills/&lt;名称&gt;/SKILL.md + scripts/ 脚本。
          仅<b class="accent">已激活</b>的 Skill 会进入索引并注入 Agent 上下文（未激活不会加载）。
        </p>
      </div>
      <div class="head-actions">
        <el-button @click="scanDir" :loading="scanning">
          <el-icon style="margin-right: 4px"><RefreshRight /></el-icon>
          扫描目录
        </el-button>
        <el-button @click="exportAll">
          <el-icon style="margin-right: 4px"><Download /></el-icon>
          导出全部
        </el-button>
        <el-button @click="importVisible = true">
          <el-icon style="margin-right: 4px"><Upload /></el-icon>
          导入
        </el-button>
        <el-button type="primary" @click="createVisible = true">
          <el-icon style="margin-right: 4px"><Plus /></el-icon>
          新建 Skill
        </el-button>
      </div>
    </div>

    <!-- 无任何 Skill：整页空提示 -->
    <el-card v-if="!loading && skills.length === 0" shadow="never" class="empty-card">
      <el-empty description="暂无 Skill，点击右上角「新建 Skill」或「扫描目录」" />
    </el-card>

    <!-- 两栏布局：左侧文件树 + 右侧详情 -->
    <div v-else class="main-grid">
      <!-- 左侧：筛选 + 文件树 -->
      <el-card shadow="never" class="tree-card" v-loading="loading">
        <div class="tree-toolbar">
          <el-input
            v-model="keyword"
            placeholder="搜索名称 / 标题 / 描述"
            clearable
            class="kw-input"
            :prefix-icon="'Search'"
          />
          <el-radio-group v-model="currentFilter" size="default" class="filter-group">
            <el-radio-button value="all">全部（{{ skills.length }}）</el-radio-button>
            <el-radio-button value="1">已启用（{{ activeCount }}）</el-radio-button>
            <el-radio-button value="0">未启用（{{ skills.length - activeCount }}）</el-radio-button>
          </el-radio-group>
        </div>

        <div class="tree-body">
          <el-empty
            v-if="!loading && visibleSkills.length === 0"
            description="没有匹配的 Skill"
            :image-size="80"
          />
          <el-tree
            v-else
            ref="treeRef"
            :data="treeData"
            node-key="key"
            highlight-current
            :expand-on-click-node="false"
            default-expand-all
            :current-node-key="selectedSkill ? selectedSkill.name : null"
            @node-click="onNodeClick"
            class="skill-tree"
          >
            <template #default="{ data }">
              <span class="tree-item">
                <el-icon class="tree-icon" :class="{ 'is-off': !data.enabled }"><Collection /></el-icon>
                <el-tooltip
                  :content="data.name && data.name !== data.label ? `目录名: ${data.name}` : ''"
                  placement="top"
                >
                  <span class="tree-label" :class="{ 'is-off': !data.enabled }">{{ data.label }}</span>
                </el-tooltip>
                <el-tooltip
                  :content="data.enabled ? '点击关闭（不再注入上下文）' : '点击激活（进入索引加载）'"
                  placement="top"
                >
                  <el-switch
                    class="tree-switch"
                    :model-value="!!data.enabled"
                    inline-prompt
                    active-text="开"
                    inactive-text="关"
                    @click.stop
                    @change="(v) => toggleSkillNode(data, v)"
                  />
                </el-tooltip>
              </span>
            </template>
          </el-tree>
        </div>
      </el-card>

      <!-- 右侧：Skill 详情 -->
      <el-card shadow="never" class="detail-card">
        <el-empty v-if="!selectedSkill" description="从左侧选择 Skill 查看详情" />

        <div v-else class="dt-wrap">
          <div class="dt-head">
            <div class="dt-title-wrap">
              <h3 class="dt-title">{{ selectedSkill.title || selectedSkill.name }}</h3>
              <span class="dt-name mono">{{ selectedSkill.name }}</span>
            </div>
            <div class="dt-tags">
              <el-tag size="small" :type="selectedSkill.enabled ? 'success' : 'info'" effect="light">
                {{ selectedSkill.enabled ? '● 已激活' : '○ 未激活' }}
              </el-tag>
              <el-tag
                v-if="selectedSkill.scripts && selectedSkill.scripts.length"
                size="small"
                type="warning"
                effect="light"
              >
                脚本 {{ selectedSkill.scripts.length }}
              </el-tag>
            </div>
          </div>

          <div v-if="selectedSkill.description" class="dt-desc">{{ selectedSkill.description }}</div>

          <div class="dt-switch">
            <span class="dt-switch-tip" :class="{ on: selectedSkill.enabled }">
              {{ selectedSkill.enabled
                ? '已激活：进入索引并注入 Agent 上下文'
                : '未激活：不会加载（可在左侧列表中打开开关）' }}
            </span>
          </div>

          <pre class="dt-content">{{ selectedSkill.content }}</pre>

          <div v-if="selectedSkill.scripts && selectedSkill.scripts.length" class="dt-scripts">
            <div class="dt-sub">附带脚本（Agent 可用 execution_tool 调用）</div>
            <div v-for="rel in selectedSkill.scripts" :key="rel" class="script-item mono">{{ rel }}</div>
          </div>

          <div class="dt-actions">
            <el-button @click="exportOne(selectedSkill)">
              <el-icon style="margin-right: 4px"><Download /></el-icon>
              导出
            </el-button>
            <el-button type="danger" @click="remove(selectedSkill)">
              <el-icon style="margin-right: 4px"><Delete /></el-icon>
              删除
            </el-button>
          </div>
        </div>
      </el-card>
    </div>

    <!-- 新建 Skill（支持附带脚本） -->
    <el-dialog v-model="createVisible" title="新建 Skill（Claude 目录格式）" width="620px">
      <el-form label-position="top">
        <el-form-item label="名称（英文+下划线，将作为目录名）" required>
          <el-input v-model="form.name" placeholder="recon_workflow" />
        </el-form-item>
        <el-form-item label="标题（中文）">
          <el-input v-model="form.title" placeholder="信息收集工作流" />
        </el-form-item>
        <el-form-item label="描述">
          <el-input v-model="form.description" />
        </el-form-item>
        <el-form-item label="内容（SKILL.md 正文）" required>
          <el-input
            v-model="form.content"
            type="textarea"
            :rows="6"
            placeholder="技能的详细步骤与提示词内容（将写入 SKILL.md）"
          />
        </el-form-item>
        <el-form-item label="附带脚本（可选，存入 skills/&lt;名称&gt;/scripts/，Agent 可用 execution_tool 调用）">
          <el-upload
            v-model:file-list="scriptFiles"
            multiple
            :auto-upload="false"
            :limit="10"
            class="script-upload"
          >
            <el-button>
              <el-icon style="margin-right: 4px"><Upload /></el-icon>
              选择脚本文件
            </el-button>
            <template #tip>
              <div class="form-tip">支持 .py / .sh / .bat / .ps1 等，最大 10 个</div>
            </template>
          </el-upload>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="createVisible = false">取消</el-button>
        <el-button type="primary" :disabled="!form.name.trim() || !form.content.trim()" :loading="creating" @click="doCreate">
          创建
        </el-button>
      </template>
    </el-dialog>

    <!-- 导入 Skill（zip 压缩包 / 文件夹） -->
    <el-dialog v-model="importVisible" title="导入 Skill" width="560px">
      <el-alert
        type="info"
        :closable="false"
        title="支持 zip 压缩包（<名称>/SKILL.md 或 skills/<名称>/SKILL.md）与文件夹导入；同名 Skill 自动创建为「原名+随机后缀」，不覆盖。导入后默认为激活状态。"
        style="margin-bottom: 16px"
      />
      <el-form label-position="top">
        <el-form-item label="方式一：上传 zip 压缩包（可拖拽）">
          <el-upload
            drag
            :auto-upload="false"
            :limit="1"
            accept=".zip"
            :on-change="onZipChange"
            :on-exceed="onZipExceed"
            :on-remove="() => (zipFile = null)"
            :file-list="zipList"
          >
            <el-icon class="el-icon--upload"><UploadFilled /></el-icon>
            <div class="el-upload__text">将 zip 拖到此处，或<em>点击选择</em></div>
            <template #tip>
              <div class="form-tip">支持单个或多个 Skill 的压缩包，可直接拖拽</div>
            </template>
          </el-upload>
        </el-form-item>
        <el-form-item label="方式二：上传文件夹（可拖拽，Chrome / Edge）">
          <div
            class="folder-drop"
            :class="{ dragging: folderDragging }"
            @dragover.prevent="folderDragging = true"
            @dragleave.prevent="folderDragging = false"
            @drop.prevent="onFolderDrop"
            @click="pickFolder"
          >
            <el-icon class="folder-drop-icon"><FolderOpened /></el-icon>
            <div class="folder-drop-text">
              将整个文件夹拖到此处，或<em>点击选择</em>
            </div>
          </div>
          <div v-if="!folderSupported" class="form-tip" style="color: var(--el-color-danger)">
            当前浏览器不支持文件夹导入，请使用 Chrome 或 Edge，或改用 zip 方式导入
          </div>
          <div v-else-if="folderFiles.length" class="form-tip">
            已选择 {{ folderFiles.length }} 个文件（{{ folderRoot || '' }}）
          </div>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="importVisible = false">取消</el-button>
        <el-button
          type="primary"
          :loading="importing"
          :disabled="!zipFile && !folderFiles.length"
          @click="doImport"
        >
          导入
        </el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { ref, computed, watch, nextTick, onActivated } from 'vue'
import { skillApi } from '../api'

const skills = ref([])
const loading = ref(false)
const scanning = ref(false)

// 筛选 / 搜索（currentFilter: 'all' | '1' | '0'）
const keyword = ref('')
const currentFilter = ref('all')

// 右侧详情：当前选中的 skill
const selectedSkill = ref(null)

// 文件树实例（数据重载后同步高亮用）
const treeRef = ref(null)

const activeCount = computed(() => skills.value.filter((s) => s.enabled).length)

// 按状态筛选 + 关键词搜索后的 skill 列表（树的数据来源）
const visibleSkills = computed(() => {
  const kw = keyword.value.trim().toLowerCase()
  const st = currentFilter.value
  return skills.value.filter((s) => {
    if (st !== 'all' && (s.enabled ? '1' : '0') !== st) return false
    if (!kw) return true
    const hay = [s.name, s.title, s.description].join(' ').toLowerCase()
    return hay.includes(kw)
  })
})

// 由 skills + 筛选状态构建左侧列表（树）：每个节点 = 一个 Skill，显示中文标题，
// 不再展示 SKILL.md / scripts 等文件节点（用户要求按 Skill 列表展示）
const treeData = computed(() =>
  visibleSkills.value.map((s) => ({
    key: s.name,
    label: s.title || s.name,   // 树节点显示标题（无标题回退目录名）
    name: s.name,
    raw: s,
    enabled: !!s.enabled,
  }))
)

// 点击节点：选中该 Skill
function onNodeClick(data) {
  if (data && data.raw) selectedSkill.value = data.raw
}

// 节点行内开关：乐观更新 + 失败回滚，避免整表重载导致状态错乱
async function toggleSkillNode(data, v) {
  const row = data.raw
  const prev = !!row.enabled
  row.enabled = v ? 1 : 0
  data.enabled = !!row.enabled
  try {
    await skillApi.toggle(row.name)
    ElMessage.success(v ? `已激活「${row.name}」，进入索引加载` : `已关闭「${row.name}」，不再加载`)
  } catch (e) {
    row.enabled = prev ? 1 : 0
    data.enabled = prev
    ElMessage.error('操作失败，请重试')
  }
}

// 筛选 / 搜索变化时，若当前选中项被过滤掉则清空选中
watch([currentFilter, keyword], () => {
  if (
    selectedSkill.value &&
    !visibleSkills.value.some((s) => s.name === selectedSkill.value.name)
  ) {
    selectedSkill.value = null
  }
})

// 数据重载 / 筛选变化后，把树高亮同步回当前选中项
function syncCurrentNode() {
  nextTick(() => {
    if (selectedSkill.value) treeRef.value?.setCurrentKey(selectedSkill.value.name)
    else treeRef.value?.setCurrentKey(null)
  })
}

const createVisible = ref(false)
const creating = ref(false)
const form = ref({ name: '', title: '', description: '', content: '' })
const scriptFiles = ref([])

// 导入状态
const importVisible = ref(false)
const importing = ref(false)
const zipFile = ref(null)
const zipList = ref([])
const folderFiles = ref([])
const folderRoot = ref('')
const folderDragging = ref(false)
const folderSupported = ref(
  typeof window !== 'undefined' && !!window.HTMLInputElement && 'webkitdirectory' in document.createElement('input')
)

function onZipChange(file) {
  zipFile.value = file.raw || file
  zipList.value = [file]
}

// limit=1 超限时静默替换（不弹窗）：清空列表后重新加入新文件
function onZipExceed(files) {
  zipList.value = []
  zipFile.value = null
  if (files && files.length) {
    const f = files[0]
    zipFile.value = f.raw || f
    zipList.value = [f]
  }
}

function pickFolder() {
  const input = document.createElement('input')
  input.type = 'file'
  input.webkitdirectory = true
  input.multiple = true
  input.onchange = (e) => {
    const list = Array.from(e.target.files || [])
    folderFiles.value = list
    if (list.length) {
      // 提取公共根目录名（第一个文件的相对路径首段）
      const first = list[0].webkitRelativePath || list[0].name
      folderRoot.value = first.split('/')[0]
    }
  }
  input.click()
}

// 拖拽文件夹：webkitGetAsEntry 递归读取目录结构与相对路径
function readDroppedDirectory(dataTransfer) {
  return new Promise((resolve) => {
    const entries = []
    for (const item of Array.from(dataTransfer.items || [])) {
      const entry = item.webkitGetAsEntry && item.webkitGetAsEntry()
      if (entry) entries.push(entry)
    }
    if (!entries.length) return resolve([])

    const files = []
    const walk = (entry, prefix) => {
      return new Promise((res) => {
        if (entry.isFile) {
          entry.file((file) => {
            // 补上 webkitRelativePath（与 webkitdirectory 选择行为一致）
            try {
              Object.defineProperty(file, 'webkitRelativePath', {
                value: prefix ? `${prefix}/${entry.name}` : entry.name,
                configurable: true,
              })
            } catch (e) {
              /* ignore */
            }
            files.push(file)
            res()
          })
        } else if (entry.isDirectory) {
          const reader = entry.createReader()
          // 目录条目可能分批返回，循环读取直到空
          const readAll = () => {
            reader.readEntries(async (batch) => {
              if (!batch.length) return res()
              for (const child of batch) {
                await walk(child, prefix ? `${prefix}/${entry.name}` : entry.name)
              }
              readAll()
            })
          }
          readAll()
        } else {
          res()
        }
      })
    }

    Promise.all(entries.map((e) => walk(e, ''))).then(() => resolve(files))
  })
}

async function onFolderDrop(e) {
  folderDragging.value = false
  try {
    const files = await readDroppedDirectory(e.dataTransfer)
    if (!files.length) {
      ElMessage.warning('未读取到文件夹内容，请确认拖入的是整个文件夹')
      return
    }
    folderFiles.value = files
    const first = files[0].webkitRelativePath || files[0].name
    folderRoot.value = first.split('/')[0]
    ElMessage.success(`已读取文件夹 ${files.length} 个文件`)
  } catch (err) {
    ElMessage.error('读取文件夹失败: ' + (err?.message || ''))
  }
}

async function doImport() {
  importing.value = true
  try {
    let res
    if (zipFile.value) {
      res = await skillApi.importZip(zipFile.value)
    } else if (folderFiles.value.length) {
      res = await skillApi.importFolder(folderFiles.value)
    }
    const d = res.data || {}
    const parts = [`导入 ${d.imported || 0} 个`]
    if (d.renamed) parts.push(`同名改名 ${d.renamed} 个`)
    if (d.skipped) parts.push(`跳过 ${d.skipped} 个`)
    ElMessage.success(parts.join('，'))
    importVisible.value = false
    zipFile.value = null
    zipList.value = []
    folderFiles.value = []
    folderRoot.value = ''
    await load()
  } catch (e) {
    /* 拦截器已提示 */
  } finally {
    importing.value = false
  }
}

async function load() {
  loading.value = true
  try {
    const res = await skillApi.list()
    skills.value = res.data
    // 数据重载后同步树高亮到当前选中项
    syncCurrentNode()
  } finally {
    loading.value = false
  }
}

async function scanDir() {
  scanning.value = true
  try {
    await skillApi.scan()
    ElMessage.success('扫描完成')
    await load()
  } finally {
    scanning.value = false
  }
}

async function doCreate() {
  creating.value = true
  try {
    const files = scriptFiles.value
      .map((f) => f.raw)
      .filter(Boolean)
    const res = await skillApi.create({
      name: form.value.name.trim(),
      title: form.value.title.trim(),
      description: form.value.description.trim(),
      content: form.value.content,
      files,
    })
    ElMessage.success(`Skill 已创建${res.data.scripts ? `，附带 ${res.data.scripts} 个脚本` : ''}`)
    createVisible.value = false
    form.value = { name: '', title: '', description: '', content: '' }
    scriptFiles.value = []
    await load()
  } catch (e) {
    /* 拦截器已提示 */
  } finally {
    creating.value = false
  }
}

async function remove(row) {
  try {
    await ElMessageBox.confirm(
      `确定删除 Skill「${row.title || row.name}」？其目录与脚本将一并删除。`,
      '删除 Skill',
      { type: 'warning', confirmButtonText: '删除', cancelButtonText: '取消' }
    )
    await skillApi.remove(row.name)
    ElMessage.warning('已删除')
    // 若删除的是当前选中项则清空右侧详情
    if (selectedSkill.value && selectedSkill.value.name === row.name) {
      selectedSkill.value = null
    }
    await load()
  } catch (e) {
    /* 取消 */
  }
}

function exportOne(row) {
  window.open(skillApi.exportUrl(row.name), '_blank')
}

function exportAll() {
  window.open(skillApi.exportUrl(), '_blank')
}

onActivated(load)
</script>

<style scoped>
.page-wrap {
  display: flex;
  flex-direction: column;
  gap: 14px;
}
.page-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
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
.accent {
  color: var(--el-color-success);
  font-weight: 600;
}
.head-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
}

/* 两栏布局：左侧 340px 固定 + 右侧自适应 */
.main-grid {
  display: flex;
  align-items: flex-start;
  gap: 14px;
  min-height: 0;
}

/* 左侧树卡片 */
.tree-card {
  width: 340px;
  flex-shrink: 0;
  border-radius: 10px;
}
.tree-toolbar {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.kw-input {
  width: 100%;
}
.filter-group {
  width: 100%;
}
.filter-group :deep(.el-radio-button) {
  flex: 1;
}
.filter-group :deep(.el-radio-button__inner) {
  width: 100%;
}
.tree-body {
  margin-top: 12px;
  max-height: calc(100vh - 330px);
  overflow-y: auto;
  padding-right: 4px;
}
.skill-tree {
  background: transparent;
}
.skill-tree :deep(.el-tree-node__content) {
  height: 34px;
}

.tree-item {
  display: flex;
  align-items: center;
  gap: 6px;
  width: 100%;
  padding-right: 4px;
}
.tree-icon {
  font-size: 15px;
  color: var(--el-text-color-secondary);
  flex-shrink: 0;
}
.tree-icon.is-off {
  color: var(--el-text-color-placeholder);
}
.tree-label {
  font-size: 13px;
  color: var(--el-text-color-regular);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  flex: 1;
  min-width: 0;
}
.tree-label.is-off {
  color: var(--el-text-color-secondary);
}
.tree-switch {
  flex-shrink: 0;
  transform: scale(0.82);
  transform-origin: right center;
}

/* 右侧详情卡片 */
.detail-card {
  flex: 1;
  min-width: 0;
  border-radius: 10px;
}
.dt-wrap {
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.dt-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}
.dt-title-wrap {
  min-width: 0;
}
.dt-title {
  margin: 0;
  font-size: 17px;
}
.dt-name {
  font-size: 12.5px;
  color: var(--el-text-color-secondary);
}
.dt-tags {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
}
.mono {
  font-family: 'JetBrains Mono', Consolas, monospace;
}
.dt-desc {
  font-size: 13px;
  color: var(--el-text-color-regular);
}
.dt-switch {
  display: flex;
  align-items: center;
  gap: 10px;
}
.dt-switch-tip {
  font-size: 12px;
  color: var(--el-text-color-secondary);
}
.dt-switch-tip.on {
  color: var(--el-color-success);
}
.dt-content {
  margin: 0;
  white-space: pre-wrap;
  word-break: break-word;
  font-size: 12.5px;
  font-family: 'JetBrains Mono', Consolas, monospace;
  max-height: 50vh;
  overflow-y: auto;
  padding: 12px;
  border-radius: 8px;
  background: var(--el-fill-color-light);
}
.dt-scripts {
  margin-top: 2px;
}
.dt-sub {
  font-size: 13px;
  font-weight: 600;
  margin-bottom: 6px;
}
.script-item {
  font-size: 12px;
  padding: 4px 10px;
  border-radius: 6px;
  background: var(--el-fill-color-light);
  margin-bottom: 4px;
  color: var(--el-text-color-regular);
}
.dt-actions {
  display: flex;
  gap: 8px;
}

.empty-card {
  border-radius: 10px;
}

.form-tip {
  font-size: 11px;
  color: var(--el-text-color-secondary);
  margin-top: 4px;
}

/* 文件夹拖拽上传区域 */
.folder-drop {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 8px;
  width: 100%;
  height: 110px;
  border: 1.5px dashed var(--el-border-color);
  border-radius: 8px;
  background: var(--el-fill-color-blank);
  cursor: pointer;
  transition: border-color 0.2s, background 0.2s;
}
.folder-drop:hover {
  border-color: var(--el-color-primary);
}
.folder-drop.dragging {
  border-color: var(--el-color-primary);
  background: var(--el-color-primary-light-9);
}
.folder-drop-icon {
  font-size: 26px;
  color: var(--el-color-primary);
}
.folder-drop-text {
  font-size: 13px;
  color: var(--el-text-color-secondary);
}
.folder-drop-text em {
  color: var(--el-color-primary);
  font-style: normal;
}
</style>