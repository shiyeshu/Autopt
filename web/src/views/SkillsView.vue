<template>
  <div class="page-wrap">
    <div class="page-head">
      <div>
        <h2>Skill 技能管理</h2>
        <p class="page-desc">
          Claude 公开目录格式：skills/&lt;名称&gt;/SKILL.md + scripts/ 脚本，激活后自动注入 Agent 上下文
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

    <el-empty v-if="!loading && skills.length === 0" description="暂无 Skill，点击右上角新建，或将 SKILL.md 放入 skills/ 目录后点击扫描" />

    <div class="skill-list">
      <el-card v-for="s in skills" :key="s.name" shadow="hover" class="skill-card">
        <div class="sc-head">
          <div class="sc-title">
            <el-icon color="#8b5cf6"><Collection /></el-icon>
            <span class="sc-name">{{ s.title || s.name }}</span>
            <span class="sc-key">{{ s.name }}</span>
            <el-tag v-if="s.scripts && s.scripts.length" size="small" type="warning" effect="light" round>
              <el-icon style="margin-right: 3px"><Files /></el-icon>
              脚本 {{ s.scripts.length }}
            </el-tag>
          </div>
          <div class="sc-status">
            <el-tag :type="s.enabled ? 'success' : 'info'" size="small" effect="light">
              {{ s.enabled ? '● 激活' : '○ 关闭' }}
            </el-tag>
          </div>
        </div>

        <div v-if="s.description" class="sc-desc">{{ s.description }}</div>

        <el-collapse>
          <el-collapse-item title="查看内容">
            <pre class="sc-content">{{ s.content }}</pre>
          </el-collapse-item>
          <el-collapse-item v-if="s.scripts && s.scripts.length" :title="`附带脚本（${s.scripts.length} 个，Agent 可调用）`">
            <div class="script-list">
              <div v-for="rel in s.scripts" :key="rel" class="script-item">
                <el-icon color="#f59e0b"><Document /></el-icon>
                <span class="mono">{{ rel }}</span>
              </div>
            </div>
          </el-collapse-item>
        </el-collapse>

        <div class="sc-actions">
          <el-button size="small" @click="exportOne(s)">
            <el-icon style="margin-right: 4px"><Download /></el-icon>
            导出
          </el-button>
          <el-button size="small" :type="s.enabled ? 'warning' : 'success'" plain @click="toggle(s)">
            {{ s.enabled ? '关闭' : '激活' }}
          </el-button>
          <el-button size="small" type="danger" plain @click="remove(s)">删除</el-button>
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
        title="支持 zip 压缩包（<名称>/SKILL.md 或 skills/<名称>/SKILL.md）与文件夹导入；同名 Skill 自动创建为「原名+随机后缀」，不覆盖"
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
import { ref, onActivated } from 'vue'
import { skillApi } from '../api'

const skills = ref([])
const loading = ref(false)
const scanning = ref(false)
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

async function toggle(s) {
  try {
    await skillApi.toggle(s.name)
    await load()
  } catch (e) {
    /* ignore */
  }
}

async function remove(s) {
  try {
    await ElMessageBox.confirm(
      `确定删除 Skill「${s.title || s.name}」？其目录与脚本将一并删除。`,
      '删除 Skill',
      { type: 'warning', confirmButtonText: '删除', cancelButtonText: '取消' }
    )
    await skillApi.remove(s.name)
    ElMessage.warning('已删除')
    await load()
  } catch (e) {
    /* 取消 */
  }
}

function exportOne(s) {
  window.open(skillApi.exportUrl(s.name), '_blank')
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
.head-actions {
  display: flex;
  align-items: center;
  gap: 8px;
}

.skill-list {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(430px, 1fr));
  gap: 14px;
}
.skill-card {
  border-radius: 10px;
}
.sc-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 8px;
}
.sc-title {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
  flex-wrap: wrap;
}
.sc-name {
  font-weight: 700;
}
.sc-key {
  font-size: 11px;
  color: var(--el-text-color-secondary);
  font-family: 'JetBrains Mono', Consolas, monospace;
}
.sc-status {
  flex-shrink: 0;
}
.sc-desc {
  font-size: 12.5px;
  color: var(--el-text-color-regular);
  margin-bottom: 6px;
}
.sc-content {
  margin: 0;
  white-space: pre-wrap;
  word-break: break-word;
  font-size: 12.5px;
  font-family: 'JetBrains Mono', Consolas, monospace;
  max-height: 300px;
  overflow-y: auto;
  padding: 10px;
  border-radius: 6px;
  background: var(--el-fill-color-light);
}
.script-list {
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.script-item {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 12.5px;
  padding: 3px 8px;
  border-radius: 6px;
  background: var(--el-fill-color-light);
}
.script-item .mono {
  color: var(--el-text-color-regular);
}
.sc-actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
  margin-top: 10px;
  padding-top: 10px;
  border-top: 1px solid var(--el-border-color-lighter);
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
