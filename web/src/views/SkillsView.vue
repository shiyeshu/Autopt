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
</style>
