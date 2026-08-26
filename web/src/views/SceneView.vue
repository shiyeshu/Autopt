<template>
  <div class="page-wrap">
    <div class="page-head">
      <div>
        <h2>任务场景管理</h2>
        <p class="page-desc">场景会注入到策略官/操作员的提示词中，影响任务测试风格（企业自测/SRC/攻防/CTF/自定义）</p>
      </div>
      <div class="head-actions">
        <el-button type="danger" plain :disabled="!selected.length" @click="batchRemove">
          <el-icon style="margin-right: 4px"><Delete /></el-icon>
          批量删除
        </el-button>
        <el-button type="primary" @click="openCreate">
          <el-icon style="margin-right: 4px"><Plus /></el-icon>
          新建场景
        </el-button>
      </div>
    </div>

    <el-empty v-if="!loading && scenes.length === 0" description="暂无场景" />

    <div class="scene-grid">
      <el-card v-for="s in paged" :key="s.id" shadow="hover" class="scene-card">
        <div class="sc-head">
          <el-checkbox :model-value="isSelected(s)" @change="(v) => toggleSelect(s, v)" />
          <div class="sc-title">
            <el-icon color="#8b5cf6"><Opportunity /></el-icon>
            <span class="sc-name">{{ s.name }}</span>
            <el-tag v-if="s.is_builtin" size="small" type="info" effect="plain">内置</el-tag>
          </div>
          <div class="sc-actions">
            <el-button size="small" @click="viewPrompt(s)">查看提示词</el-button>
            <el-button v-if="!s.is_builtin" size="small" type="primary" plain @click="openEdit(s)">编辑</el-button>
            <el-button v-if="!s.is_builtin" size="small" type="danger" plain @click="removeScene(s)">删除</el-button>
          </div>
        </div>
        <div class="sc-desc">{{ s.description || '（无描述）' }}</div>
        <div class="sc-prompt-preview">{{ preview(s.prompt, 120) }}</div>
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

    <!-- 新建 / 编辑 -->
    <el-dialog v-model="editVisible" :title="editing ? `编辑场景：${editing.name}` : '新建场景'" width="620px">
      <el-form label-position="top">
        <el-form-item label="名称" required>
          <el-input v-model="form.name" placeholder="例如: 供应链测试" />
        </el-form-item>
        <el-form-item label="描述（一句话说明适用场景）">
          <el-input v-model="form.description" />
        </el-form-item>
        <el-form-item label="提示词（注入 Agent，详细定制测试风格）" required>
          <el-input
            v-model="form.prompt"
            type="textarea"
            :rows="10"
            placeholder="【任务场景：xxx】&#10;本场景……&#10;■ 核心目标：&#10;■ 测试风格：&#10;■ 注意事项："
          />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="editVisible = false">取消</el-button>
        <el-button type="primary" :disabled="!form.name.trim() || !form.prompt.trim()" @click="save">
          保存
        </el-button>
      </template>
    </el-dialog>

    <!-- 查看提示词 -->
    <el-dialog v-model="viewVisible" :title="`提示词 - ${currentScene?.name || ''}`" width="640px">
      <pre class="prompt-view">{{ currentScene?.prompt }}</pre>
    </el-dialog>
  </div>
</template>

<script setup>
import { ref, computed, watch, onActivated } from 'vue'
import { sceneApi } from '../api'

const scenes = ref([])
const loading = ref(false)

// 分页
const page = ref(1)
const pageSize = ref(20)
const filtered = computed(() => scenes.value)
const paged = computed(() => {
  const start = (page.value - 1) * pageSize.value
  return filtered.value.slice(start, start + pageSize.value)
})
function clampPage() {
  const maxPage = Math.max(1, Math.ceil(filtered.value.length / pageSize.value))
  if (page.value > maxPage) page.value = maxPage
}
watch(filtered, clampPage)

// 批量删除（后端会自动跳过内置场景）
const selected = ref([])
function isSelected(s) {
  return selected.value.includes(s)
}
function toggleSelect(s, checked) {
  if (checked) {
    if (!selected.value.includes(s)) selected.value.push(s)
  } else {
    selected.value = selected.value.filter((x) => x !== s)
  }
}
async function batchRemove() {
  if (!selected.value.length) return
  await ElMessageBox.confirm(`确定删除选中的 ${selected.value.length} 个项目？`, '批量删除', {
    type: 'warning',
  })
  await sceneApi.batchRemove(selected.value.map((s) => s.id))
  ElMessage.success('已删除')
  selected.value = []
  await load()
}

const editVisible = ref(false)
const editing = ref(null)
const form = ref({ name: '', description: '', prompt: '' })

const viewVisible = ref(false)
const currentScene = ref(null)

function preview(text, len) {
  const t = String(text || '')
  return t.length > len ? t.slice(0, len) + '...' : t
}

async function load() {
  loading.value = true
  try {
    const res = await sceneApi.list()
    scenes.value = res.data
  } finally {
    loading.value = false
  }
}

function openCreate() {
  editing.value = null
  form.value = { name: '', description: '', prompt: '' }
  editVisible.value = true
}

function openEdit(s) {
  editing.value = s
  form.value = { name: s.name, description: s.description || '', prompt: s.prompt || '' }
  editVisible.value = true
}

async function save() {
  try {
    if (editing.value) {
      // 自定义场景先删后建（保持简单），或直接新增同名？用删+建
      await sceneApi.remove(editing.value.id)
      await sceneApi.create({
        name: form.value.name.trim(),
        description: form.value.description.trim(),
        prompt: form.value.prompt.trim(),
      })
      ElMessage.success('场景已更新')
    } else {
      await sceneApi.create({
        name: form.value.name.trim(),
        description: form.value.description.trim(),
        prompt: form.value.prompt.trim(),
      })
      ElMessage.success('场景已创建')
    }
    editVisible.value = false
    await load()
  } catch (e) {
    /* 拦截器已提示 */
  }
}

async function removeScene(s) {
  try {
    await ElMessageBox.confirm(`确定删除场景「${s.name}」？`, '删除场景', {
      type: 'warning',
      confirmButtonText: '删除',
      cancelButtonText: '取消',
    })
    await sceneApi.remove(s.id)
    ElMessage.warning('场景已删除')
    await load()
  } catch (e) {
    /* 取消 */
  }
}

function viewPrompt(s) {
  currentScene.value = s
  viewVisible.value = true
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
.pager-row {
  display: flex;
  justify-content: flex-end;
  margin-top: 12px;
}
.scene-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(380px, 1fr));
  gap: 14px;
}
.scene-card {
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
}
.sc-name {
  font-weight: 700;
}
.sc-actions {
  display: flex;
  gap: 4px;
  flex-shrink: 0;
}
.sc-desc {
  font-size: 13px;
  color: var(--el-text-color-regular);
  margin-bottom: 6px;
}
.sc-prompt-preview {
  font-size: 12px;
  color: var(--el-text-color-secondary);
  white-space: pre-wrap;
  word-break: break-all;
  background: var(--el-fill-color-light);
  border-radius: 6px;
  padding: 8px 10px;
  max-height: 90px;
  overflow: hidden;
}
.prompt-view {
  margin: 0;
  white-space: pre-wrap;
  word-break: break-word;
  font-size: 13px;
  line-height: 1.8;
  font-family: inherit;
  max-height: 480px;
  overflow-y: auto;
  padding: 12px;
  border-radius: 8px;
  background: var(--el-fill-color-light);
}
</style>
