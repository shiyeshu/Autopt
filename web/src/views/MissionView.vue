<template>
  <div class="mission-view">
    <div class="mission-main">
      <!-- 左侧：任务控制 / 任务列表 -->
      <div class="control-card">
        <el-tabs v-model="activeLeftTab" class="left-tabs">
          <!-- Tab 1: 任务控制 -->
          <el-tab-pane label="任务控制" name="control">
            <el-form label-position="top" size="default">
              <el-form-item>
                <template #label>
                  <span class="field-label"><el-icon><Folder /></el-icon> 所属项目</span>
                </template>
                <el-select
                  v-model="projectId"
                  placeholder="选择项目"
                  style="width: 100%"
                  @change="onProjectChange"
                >
                  <el-option
                    v-for="p in projectOptions"
                    :key="p.value"
                    :label="p.label"
                    :value="p.value"
                  />
                </el-select>
              </el-form-item>

              <el-form-item label="启动方式">
                <el-radio-group v-model="startMode" size="small" aria-label="任务启动方式">
                  <el-radio-button value="language" :disabled="engine === 'legacy'">自然语言</el-radio-button>
                  <el-radio-button value="targets">多目标</el-radio-button>
                </el-radio-group>
              </el-form-item>

              <el-form-item v-if="startMode === 'targets'" label="任务目标">
                <el-input
                  v-model="target"
                  type="textarea"
                  :autosize="{ minRows: 3, maxRows: 7 }"
                  placeholder="每行一个域名、IP 或 URL"
                  aria-label="任务目标列表"
                >
                  <template #prefix>
                    <el-icon><Aim /></el-icon>
                  </template>
                </el-input>
              </el-form-item>

              <el-form-item v-if="startMode === 'targets'" label="任务指令（可选）">
                <el-input v-model="taskInstruction" type="textarea" :autosize="{ minRows: 3, maxRows: 7 }" placeholder="描述本次任务的目标、测试方向、约束和完成要求" aria-label="新任务指令" />
              </el-form-item>
              <el-form-item v-else label="任务描述">
                <el-input v-model="taskInstruction" type="textarea" :autosize="{ minRows: 6, maxRows: 12 }" placeholder="例如：测试 https://example.com 的业务接口，探索关联子域；只读验证，排除支付服务。" aria-label="自然语言任务" />
              </el-form-item>

          <div class="two-col">
            <el-form-item :class="{ 'unit-limit-field': engine === 'continuous' }">
              <template #label>
                <span class="field-label"><el-icon><Lock /></el-icon> 测试单元上限</span>
              </template>
              <el-radio-group v-if="engine === 'continuous'" v-model="completionMode" size="small" class="completion-mode" aria-label="任务结束方式">
                <el-radio-button value="bounded">指定上限</el-radio-button>
                <el-radio-button value="autonomous">AI 自主结束</el-radio-button>
              </el-radio-group>
              <el-input-number v-if="engine === 'legacy' || completionMode === 'bounded'" v-model="safetyLimit" :min="1" :max="1000" style="width: 100%" />
              <div class="field-tip">准备、工具查询和报告不占用测试单元</div>
            </el-form-item>
            <el-form-item v-if="engine === 'legacy'">
              <template #label>
                <span class="field-label"><el-icon><ChatLineSquare /></el-icon> 谏言上限(次)</span>
              </template>
              <el-input-number v-model="debateLimit" :min="0" :max="20" style="width: 100%" />
              <div class="field-tip">指挥官↔副官意见相左回炉重试上限</div>
            </el-form-item>
          </div>

          <div class="two-col">
            <el-form-item label="执行引擎">
              <el-select v-model="engine" style="width:100%">
                <el-option label="连续主线（推荐）" value="continuous" />
                <el-option label="旧流程（兼容）" value="legacy" />
              </el-select>
            </el-form-item>
            <el-form-item v-if="engine === 'continuous'" label="异步影子审查">
              <el-switch v-model="shadowEnabled" />
            </el-form-item>
          </div>
          <div class="two-col">
            <el-form-item>
              <template #label>
                <span class="field-label">
                  <el-icon><Opportunity /></el-icon> 任务类型
                </span>
              </template>
              <el-select v-model="sceneId" placeholder="默认（无特殊场景）" clearable style="width: 100%">
                <el-option label="默认（无特殊场景）" value="" />
                <el-option
                  v-for="s in scenes"
                  :key="s.id"
                  :label="`${s.name}${s.description ? ' - ' + s.description : ''}`"
                  :value="s.id"
                />
              </el-select>
            </el-form-item>
          </div>

          <el-collapse v-if="engine === 'continuous'" style="margin-bottom:12px">
            <el-collapse-item v-if="currentTask" :title="`当前任务范围 · ${currentTask.targets?.length || 1} 个初始目标`" name="scope">
              <div class="scope-section"><strong>初始目标</strong><div v-for="item in currentTask.targets || [currentTask.target]" :key="item">{{ item }}</div></div>
              <div v-if="currentTask.scope?.scope_roots?.length" class="scope-section"><strong>关联资产探索范围</strong><div v-for="item in currentTask.scope.scope_roots" :key="item">{{ item }} 及其子域</div></div>
              <div v-if="currentTask.scope?.excluded_hosts?.length" class="scope-section"><strong>排除主机</strong><div v-for="item in currentTask.scope.excluded_hosts" :key="item">{{ item }}</div></div>
            </el-collapse-item>
            <el-collapse-item title="目标范围与可选限制" name="budgets">
              <div class="field-tip">以下限制均为可选，0 表示不限制。</div>
              <el-form-item label="目标 HTTP 请求上限（0 不限制）"><el-input-number v-model="targetRequestLimit" :min="0" :max="20000" /></el-form-item>
              <el-form-item label="工具准备调用上限（0 不限制）"><el-input-number v-model="preparationLimit" :min="0" :max="200" /></el-form-item>
              <el-form-item label="MAIN 累计 Token 上限（0 不限制）"><el-input-number v-model="tokenLimit" :min="0" :max="16000000" :step="64000" /></el-form-item>
              <div class="field-tip">仅手动填写正数时限制累计模型输入和输出；与上下文窗口大小无关。</div>
              <el-form-item label="任务总时限/秒（0 不限制）"><el-input-number v-model="wallLimit" :min="0" :max="86400" /></el-form-item>
              <el-form-item label="额外授权主机（逗号或换行分隔）"><el-input v-model="scopeHosts" type="textarea" :rows="2" /></el-form-item>
              <el-form-item label="启用第三方批量扫描（请求数由工具控制）"><el-switch v-model="allowUnmeteredTools" /></el-form-item>
              <div class="field-tip">仅测试明确列入范围的主机；发现子域不会自动扩展范围。第三方扫描器的网络动作单独记录。</div>
            </el-collapse-item>
          </el-collapse>
          <div class="ctrl-btns">
            <el-button
              type="primary"
              class="start-btn"
              :loading="starting"
              :disabled="starting || (currentTask && currentTask.running)"
              @click="handleStart"
            >
              <el-icon style="margin-right: 6px"><Rocket /></el-icon>
              START
            </el-button>

            <el-button
              type="danger"
              class="stop-btn"
              :disabled="!(currentTask && currentTask.running)"
              @click="handleStop"
            >
              <el-icon style="margin-right: 6px"><VideoPause /></el-icon>
              STOP
            </el-button>
          </div>

          <!-- 恢复会话提示 / 继续任务 -->
          <el-alert
            v-if="pendingResumeId && !(currentTask && currentTask.running)"
            type="info"
            :closable="false"
            class="resume-alert"
          >
            <template #title>
              <el-icon style="margin-right: 4px"><RefreshRight /></el-icon>
              已加载历史会话上下文（任务 #{{ pendingResumeId }}），点击 START 将从上次进度继续
            </template>
          </el-alert>
          <el-button
            v-if="canContinue"
            class="continue-btn"
            @click="openContinue"
          >
            <el-icon style="margin-right: 6px"><RefreshRight /></el-icon>
            继续任务
          </el-button>

          <!-- Mission Artifacts -->
          <div class="artifacts" v-if="hasReport">
            <div class="artifacts-title">
              <el-icon><Box /></el-icon>
              <span>Mission Artifacts</span>
            </div>
            <div class="artifact-btns">
              <el-button
                class="artifact-btn"
                :disabled="!currentReport.md"
                @click="downloadReport('md')"
              >
                <el-icon><Document /></el-icon>
                Report.md
              </el-button>
              <el-button
                class="artifact-btn"
                :disabled="!currentReport.html"
                @click="downloadReport('html')"
              >
                <el-icon><DataAnalysis /></el-icon>
                Report.html
              </el-button>
            </div>
          </div>

          <el-alert
            v-if="currentTask?.stop_reason?.kind === 'budget'"
            type="warning"
            :title="currentTask.stop_reason.message"
            :closable="false"
            class="err-alert"
          />
          <el-alert
            v-if="currentTask && currentTask.last_error"
            type="error"
            :title="'上次任务失败: ' + currentTask.last_error"
            :closable="false"
            class="err-alert"
          />

          </el-form>
          </el-tab-pane>

          <!-- Tab 2: 任务列表（多任务切换） -->
          <el-tab-pane label="任务列表" name="tasks">
            <div class="task-list-wrap">
              <el-empty v-if="!missions.length" description="暂无任务" :image-size="60" />
              <div v-for="m in missions" :key="m.task_id" class="task-item" :class="{ active: m.task_id === currentTaskId }">
                <div class="task-item-head">
                  <span class="task-item-id">#{{ m.task_id }}</span>
                  <span class="task-item-status" :class="'ts-' + m.status">
                    <span v-if="m.running" class="pulse-dot"></span>
                    {{ taskStatusText(m.status) }}
                  </span>
                </div>
                <div class="task-item-target">{{ m.target || '-' }}</div>
                <div class="task-item-meta">
                  测试单元 {{ m.current_round || 0 }} / {{ m.max_rounds || '不限制' }}
                  <span v-if="m.current_round">· {{ m.target }}</span>
                </div>
                <div class="task-item-actions">
                  <el-button size="small" type="primary" plain @click="selectTask(m)">查看</el-button>
                  <el-button v-if="m.running" size="small" type="danger" plain @click="stopTask(m)">停止</el-button>
                </div>
              </div>
            </div>
          </el-tab-pane>
        </el-tabs>
      </div>

      <!-- 右侧：运行日志 + 进度与资产图谱 -->
      <div class="terminal-wrap">
        <el-tabs v-model="activeRightTab" class="right-tabs">
          <!-- Tab 1: 运行日志 -->
          <el-tab-pane label="运行日志" name="log">
            <div class="terminal-header">
              <div class="th-left">
                <el-icon color="var(--el-text-color-primary)"><Monitor /></el-icon>
                <span class="th-title">Execution Log</span>
                <span class="th-sub">模拟终端 · 按角色着色</span>
              </div>
              <div class="th-right">
                <span
                  class="th-status"
                  :class="statusClass"
                >
                  ● {{ statusText }}
                </span>
                <span v-if="currentTask && currentTask.current_round" class="th-round">
                  {{ currentTask.current_round }}/{{ currentTask.max_rounds || '不限制' }}
                </span>
                <span
                  v-if="currentTask && currentTask.progress_summary"
                  class="th-progress"
                  :title="currentTask.progress_summary"
                >{{ currentTask.progress_summary }}</span>
                <el-button
                  text
                  :type="paused ? 'success' : 'warning'"
                  @click="togglePause"
                >
                  <el-icon style="margin-right: 4px">
                    <VideoPlay v-if="paused" /><VideoPause v-else />
                  </el-icon>
                  {{ paused ? '恢复日志' : '暂停日志' }}
                </el-button>
                <el-button text circle @click="clearTerminal" title="清空终端">
                  <el-icon><Delete /></el-icon>
                </el-button>
              </div>
            </div>
            <div class="terminal-body-wrap">
              <Terminal
                ref="terminalRef"
                :paused="paused"
                :task-id="currentTaskId"
                @mission="onMission"
              />
            </div>
          </el-tab-pane>

          <!-- Tab 2: 进度与资产图谱 -->
          <el-tab-pane :label="`异步审查 (${currentTask?.shadow_reviews?.length || 0})`" name="reviews">
            <ShadowReviews :reviews="currentTask?.shadow_reviews || []" :refresh="loadMissions" />
          </el-tab-pane>
          <el-tab-pane label="进度与资产图谱" name="graph">
            <div class="graph-tab">
              <div class="progress-row">
                <div class="progress-info">
                  <span class="pi-label">任务 #{{ currentTaskId || '-' }}</span>
                  <span v-if="currentTask" class="pi-target">{{ currentTask.target }}</span>
                  <span
                    v-if="currentTask && currentTask.progress_summary"
                    class="pi-progress"
                    :title="currentTask.progress_summary"
                  >{{ currentTask.progress_summary }}</span>
                </div>
                <div v-if="currentTask" class="progress-bar">
                  <div class="field-tip">已执行测试单元：{{ currentTask.budget_usage?.test_units ?? currentTask.current_round ?? 0 }} / {{ currentTask.max_rounds || '不限制，AI 自主结束' }}</div>
                  <el-progress
                    v-if="currentTask.max_rounds"
                    :percentage="roundPercent"
                    :status="currentTask.running ? '' : (currentTask.status === 'completed' ? 'success' : undefined)"
                    :stroke-width="14"
                  >
                    <span class="progress-text">测试单元 {{ currentTask.budget_usage?.test_units ?? currentTask.current_round ?? 0 }} / {{ currentTask.max_rounds || 0 }}</span>
                  </el-progress>
                </div>
                <div v-else class="progress-empty">未选择任务</div>
                <div v-if="currentTask" class="field-tip" style="padding:12px;line-height:2">
                  引擎：{{ currentTask.engine || 'legacy' }} · 阶段：{{ currentTask.main_state || currentTask.status }}
                  <br />目标请求：{{ currentTask.budget_usage?.target_requests ?? '未计量' }} · 工具调用：{{ currentTask.budget_usage?.tool_calls || 0 }}
                  · 网络工具动作：{{ currentTask.budget_usage?.network_tool_actions || 0 }}
                  · 准备：{{ currentTask.budget_usage?.preparation_calls || 0 }} · 模型调用：{{ currentTask.budget_usage?.model_calls || 0 }}
                  <br />MAIN 累计 Token：{{ (currentTask.budget_usage?.tokens || 0).toLocaleString() }} / {{ currentTask.effective_config?.budgets?.tokens?.toLocaleString() ?? '不限制' }}
                  · SHADOW：{{ (currentTask.budget_usage?.shadow_tokens || 0).toLocaleString() }}
                  <br />已确认：{{ (currentTask.findings || []).filter(f => f.status === 'confirmed').length }}
                  · 待验证：{{ (currentTask.findings || []).filter(f => f.status === 'uncertain').length }}
                  · 报告：{{ currentTask.report_status || 'pending' }}
                  <div v-for="h in currentTask.hypotheses || []" :key="h.hypothesis_id">{{ h.claim }} — {{ h.status }}</div>
                </div>
                <div class="graph-assets">
                  <AssetGraph :assets="taskAssets" :task-id="currentTaskId" />
                </div>
              </div>
            </div>
          </el-tab-pane>
        </el-tabs>
        <form class="task-composer" @submit.prevent="sendInterrupt">
          <div class="composer-heading"><span>{{ currentTask?.running ? '人工插话' : '追加指令' }}</span><span class="composer-target">{{ currentTaskId ? `任务 #${currentTaskId}` : '未选择任务' }}</span><span v-if="interruptNotice" class="composer-notice" role="status">{{ interruptNotice }}</span></div>
          <div class="composer-input">
            <el-input v-model="interruptText" type="textarea" :autosize="{ minRows: 2, maxRows: 4 }" :disabled="!currentTaskId" placeholder="补充测试方向或约束" aria-label="人工任务指令" />
            <el-button type="primary" native-type="submit" :loading="interruptSending" :disabled="!currentTaskId || !interruptText.trim()"><el-icon><Promotion /></el-icon>{{ currentTask?.running ? '发送插话' : '继续并发送' }}</el-button>
          </div>
        </form>
      </div>
    </div>

    <!-- 继续任务对话框（可自定义轮次 + 追加需求） -->
    <el-dialog
      v-model="continueVisible"
      :title="`继续任务 #${currentTaskId || ''}`"
      width="480px"
    >
      <el-alert
        type="info"
        :closable="false"
        title="将携带上次任务的全部历史上下文继续执行"
        style="margin-bottom: 14px"
      />
      <el-form label-position="top">
        <el-form-item label="本次继续执行的轮次数">
          <el-radio-group v-if="currentTask?.engine === 'continuous'" v-model="continueMode" size="small" class="completion-mode" aria-label="续跑结束方式">
            <el-radio-button value="bounded">指定上限</el-radio-button>
            <el-radio-button value="autonomous">AI 自主结束</el-radio-button>
          </el-radio-group>
          <el-input-number v-if="currentTask?.engine !== 'continuous' || continueMode === 'bounded'" v-model="continueRounds" :min="1" :max="1000" style="width: 100%" />
        </el-form-item>
        <el-form-item label="本次续跑 Token 上限（0 不限制）">
          <el-input-number v-model="continueTokens" :min="0" :max="16000000" :step="64000" style="width: 100%" />
        </el-form-item>
        <el-form-item label="追加需求（可选，作为插话注入下一轮）">
          <el-input
            v-model="continueReq"
            type="textarea"
            :rows="3"
            placeholder="例如: 继续深入挖掘 8080 端口服务漏洞"
          />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="continueVisible = false">取消</el-button>
        <el-button type="primary" :loading="starting" @click="doContinue">开始继续</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { ref, computed, watch, onMounted, onActivated } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import Terminal from '../components/Terminal.vue'
import AssetGraph from '../components/AssetGraph.vue'
import ShadowReviews from '../components/ShadowReviews.vue'
import api from '../api'
import { missionApi, projectApi, reportApi, sceneApi, taskApi } from '../api'
import { appStore } from '../stores/app'

const route = useRoute()
const router = useRouter()

// ---------- 多任务：任务列表与当前任务 ----------
const missions = ref([])
const currentTaskId = ref(null)
const activeLeftTab = ref('control')
const activeRightTab = ref('log')
const taskAssets = ref([])

const currentTask = computed(
  () => missions.value.find((m) => m.task_id === currentTaskId.value) || null
)
const runningMissions = computed(() => missions.value.filter((m) => m.running))
const doneMissions = computed(() => missions.value.filter((m) => !m.running))

const roundPercent = computed(() => {
  const t = currentTask.value
  if (!t || !t.max_rounds) return 0
  return Math.min(100, Math.round(((t.budget_usage?.test_units ?? t.current_round ?? 0) / t.max_rounds) * 100))
})

function taskStatusText(s) {
  return {
    running: '运行中',
    stopping: '停止中',
    completed: '已完成',
    failed: '失败',
    stopped: '已停止',
    idle: '空闲',
  }[s] || s || '空闲'
}

async function loadMissions() {
  try {
    const res = await missionApi.list()
    missions.value = res.data
    // 不自动聚焦任何任务：保持新建状态（START 始终可用，可随时发起新任务）；
    // 运行中/历史任务通过左侧"任务列表"tab 手动点击查看。
    // 仅当当前选择已失效（任务被清理/不存在）时重置为空。
    if (!currentTaskId.value || !res.data.some((m) => m.task_id === currentTaskId.value)) {
      currentTaskId.value = null
      appStore.currentTaskId = null
      taskAssets.value = []
    }
  } catch (e) {
    /* ignore */
  }
}

function onSelectTask() {
  appStore.currentTaskId = currentTaskId.value
  pollCurrentStatus()
  loadTaskAssets()
}

// 任务列表：切换当前查看的任务
function selectTask(m) {
  if (!m || !m.task_id) return
  currentTaskId.value = m.task_id
  appStore.currentTaskId = m.task_id
  pollCurrentStatus()
  loadTaskAssets()
}

async function stopTask(m) {
  if (!m || !m.running) return
  try {
    await ElMessageBox.confirm(`确定停止任务 #${m.task_id}（${m.target || ''}）？`, '停止任务', {
      type: 'warning',
      confirmButtonText: '停止',
      cancelButtonText: '取消',
    })
    await missionApi.stop(m.task_id)
    const idx = missions.value.findIndex((x) => x.task_id === m.task_id)
    if (idx >= 0) missions.value[idx] = { ...missions.value[idx], status: 'stopping' }
    ElMessage.warning('正在停止...')
  } catch (e) {
    /* 取消 */
  }
}

async function pollCurrentStatus() {
  if (!currentTaskId.value) return
  try {
    const res = await missionApi.status(currentTaskId.value)
    const payload = res.data
    const idx = missions.value.findIndex((m) => m.task_id === payload.task_id)
    if (idx >= 0) missions.value[idx] = { ...missions.value[idx], ...payload }
    else missions.value.unshift(payload)
    onMission(payload)
  } catch (e) {
    /* ignore */
  }
}

async function loadTaskAssets() {
  if (!currentTaskId.value) {
    taskAssets.value = []
    return
  }
  try {
    const res = await taskApi.assets(currentTaskId.value)
    taskAssets.value = res.data
  } catch (e) {
    /* ignore */
  }
}

// ---------- Mission Control ----------
const TEMP_PROJECT_ID = '__temp__'
const projectOptions = ref([{ label: '🕐 临时项目（默认）', value: TEMP_PROJECT_ID }])
const projectId = ref(TEMP_PROJECT_ID)
const target = ref('')
const startMode = ref('language')
const taskInstruction = ref('')
const completionMode = ref('bounded')
const safetyLimit = ref(50)   // 对话式循环安全上限（防死循环兜底）
const debateLimit = ref(3)    // 指挥官↔副官谏言回炉重试上限
const engine = ref('continuous')
watch(engine, value => { if (value === 'legacy') startMode.value = 'targets' })
const shadowEnabled = ref(false)
const targetRequestLimit = ref(0)
const preparationLimit = ref(0)
const tokenLimit = ref(0)
const wallLimit = ref(0)
const scopeHosts = ref('')
const allowUnmeteredTools = ref(false)
const starting = ref(false)

// 任务类型（场景）——只做选择，管理在"任务场景"页面
const scenes = ref([])
const sceneId = ref(null)

async function loadScenes() {
  try {
    const res = await sceneApi.list()
    scenes.value = res.data
  } catch (e) {
    /* ignore */
  }
}

async function loadProjects() {
  try {
    const res = await projectApi.list()
    const opts = [{ label: '🕐 临时项目（默认）', value: TEMP_PROJECT_ID }]
    for (const p of res.data) {
      opts.push({ label: p.name, value: p.id })
    }
    opts.push({ label: '➕ 创建新项目...', value: '__new__' })
    projectOptions.value = opts
  } catch (e) {
    /* ignore */
  }
}

async function onProjectChange(val) {
  if (val === '__new__') {
    try {
      const { value } = await ElMessageBox.prompt('请输入新项目名称', '创建新项目', {
        confirmButtonText: '创建',
        cancelButtonText: '取消',
        inputPlaceholder: '项目名称',
      })
      const name = (value || '').trim()
      if (!name) {
        ElMessage.warning('项目名称不能为空')
        projectId.value = TEMP_PROJECT_ID
        return
      }
      const res = await projectApi.create(name, '')
      await loadProjects()
      projectId.value = res.data.id
      ElMessage.success(`项目 '${name}' 已创建并选中`)
    } catch (e) {
      projectId.value = TEMP_PROJECT_ID
    }
  }
}

// 从历史会话"恢复"跳转过来时预填目标 + 记录待续跑任务
const pendingResumeId = ref(null)

function applyResumeTarget() {
  if (appStore.resumeTarget) {
    target.value = appStore.resumeTarget
    startMode.value = 'targets'
    appStore.resumeTarget = ''
  } else if (route.query.target) {
    target.value = String(route.query.target)
    startMode.value = 'targets'
  }
  if (appStore.resumeTaskId) {
    pendingResumeId.value = appStore.resumeTaskId
    appStore.resumeTaskId = null
  }
}

// 当前任务完成后可继续（携带上次任务上下文再跑 N 轮）
const canContinue = computed(
  () =>
    !!currentTaskId.value &&
    !(currentTask.value && currentTask.value.running) &&
    ['completed', 'stopped', 'failed', 'idle'].includes(currentTask.value ? currentTask.value.status : 'idle') &&
    !pendingResumeId.value
)

function startMissionPayload(extra = {}) {
  const targets = target.value.split(/\r?\n/).map(value => value.trim()).filter(Boolean)
  const t = targets[0] || ''
  const pid = projectId.value === TEMP_PROJECT_ID || projectId.value === '__new__'
    ? null
    : Number(projectId.value)
  const now = new Date().toLocaleTimeString('zh-CN', { hour12: false })
  return {
    target: startMode.value === 'targets' ? t : '',
    targets: startMode.value === 'targets' ? targets : null,
    start_mode: extra.resume_task_id ? undefined : startMode.value,
    max_rounds: engine.value === 'continuous' && completionMode.value === 'autonomous' ? 0 : Math.max(1, Math.floor(safetyLimit.value || 50)),
    requirement: taskInstruction.value.trim(),
    project_id: pid,
    scene_id: sceneId.value || null,
    debate_limit: Math.max(0, Math.floor(debateLimit.value ?? 3)),
    engine: extra.resume_task_id ? undefined : engine.value,
    shadow_review: extra.resume_task_id ? undefined : (shadowEnabled.value ? 'async' : 'off'),
    budgets: extra.resume_task_id ? { tokens: tokenLimit.value } : engine.value === 'legacy' ? undefined : {
      preparation_calls: preparationLimit.value,
      ...(tokenLimit.value ? { tokens: tokenLimit.value } : {}),
      ...(targetRequestLimit.value ? { target_requests: targetRequestLimit.value } : {}),
      ...(wallLimit.value ? { wall_seconds: wallLimit.value } : {}),
      scope_hosts: scopeHosts.value.split(/[,\n]/).map(s => s.trim()).filter(Boolean),
      allow_unmetered_tools: allowUnmeteredTools.value,
    },
    task_title: extra.resume_task_id ? `${t}（续 #${extra.resume_task_id}） ${now}` : startMode.value === 'language' ? taskInstruction.value.trim().slice(0, 80) : `${t}${targets.length > 1 ? ` 等 ${targets.length} 个目标` : ''} (${now})`,
    ...extra,
  }
}

async function handleStart() {
  const t = target.value.trim()
  if (startMode.value === 'language' ? !taskInstruction.value.trim() : !t) {
    ElMessage.warning(startMode.value === 'language' ? '请输入任务描述' : '请输入任务目标，每行一个')
    return
  }
  starting.value = true
  try {
    const extra = pendingResumeId.value ? { resume_task_id: pendingResumeId.value } : {}
    if (extra.resume_task_id && appStore.resumeRequirement) {
      extra.requirement = [appStore.resumeRequirement, taskInstruction.value.trim()].filter(Boolean).join('\n')
    }
    const isResume = !!extra.resume_task_id
    const res = await missionApi.start(startMissionPayload(extra))
    appStore.updateMission(res.data)
    // 聚焦新启动的任务
    if (res.data.task_id) {
      currentTaskId.value = res.data.task_id
      appStore.currentTaskId = res.data.task_id
    }
    pendingResumeId.value = null
    appStore.resumeRequirement = ''
    if (terminalRef.value) terminalRef.value.clear()
    await loadMissions()
    ElMessage.success(isResume ? '任务已启动，将延续历史会话上下文' : '任务已启动')
  } catch (e) {
    ElMessage.error(e?.response?.data?.detail || e?.message || '任务启动失败')
  } finally {
    starting.value = false
  }
}

// 继续任务：携带上次任务上下文，可自定义轮次与追加需求（作为插话注入）
const continueVisible = ref(false)
const continueRounds = ref(3)
const continueMode = ref('bounded')
const continueTokens = ref(0)
const continueReq = ref('')

function openContinue() {
  continueMode.value = currentTask.value?.engine === 'continuous' && currentTask.value?.max_rounds === 0 ? 'autonomous' : 'bounded'
  continueRounds.value = Math.max(1, Math.floor(safetyLimit.value || 50))
  continueReq.value = ''
  continueTokens.value = 0
  continueVisible.value = true
}

async function doContinue() {
  const lastTaskId = currentTaskId.value
  const cur = currentTask.value
  if (!lastTaskId || (cur && cur.running)) return
  starting.value = true
  try {
    const rounds = cur?.engine === 'continuous' && continueMode.value === 'autonomous' ? 0 : Math.max(1, Math.floor(continueRounds.value || 1))
    const content = continueReq.value.trim() || '请继续上次任务'
    // 统一机制：已停止任务输入 = 继续（恢复+追加需求）
    const res = await missionApi.taskInput(lastTaskId, content, rounds,
      { tokens: continueTokens.value })
    continueVisible.value = false
    if (res.data.task) {
      appStore.updateMission(res.data.task)
      if (res.data.task.task_id) {
        currentTaskId.value = res.data.task.task_id
        appStore.currentTaskId = res.data.task.task_id
      }
      if (terminalRef.value) terminalRef.value.clear()
      await loadMissions()
      ElMessage.success('任务已继续，正在加载历史上下文...')
    } else {
      ElMessage.warning('任务未处于可继续状态')
    }
  } catch (e) {
    /* 拦截器已提示 */
  } finally {
    starting.value = false
  }
}

async function handleStop() {
  const tid = currentTaskId.value
  if (!tid) {
    ElMessage.warning('没有可停止的任务')
    return
  }
  try {
    await ElMessageBox.confirm('确定要停止当前任务吗？运行中的子进程将被终止。', '停止任务', {
      confirmButtonText: '停止',
      cancelButtonText: '取消',
      type: 'warning',
    })
    await missionApi.stop(tid)
    const idx = missions.value.findIndex((m) => m.task_id === tid)
    if (idx >= 0) missions.value[idx] = { ...missions.value[idx], status: 'stopping' }
    // 状态栏立即进入 STOPPING（不等 WS 事件，停止需等当前轮走完）
    if (!currentTaskId.value || tid === currentTaskId.value) {
      statusText.value = 'STOPPING'
    }
    ElMessage.warning('正在停止（需等当前轮次执行完）...')
  } catch (e) {
    /* 取消 */
  }
}

// 报告下载（axios blob 方式最可靠：自动携带 Authorization token，不受 a 标签下载行为影响）
async function downloadReport(type) {
  const name = currentReport.value[type]
  if (!name) return
  try {
    // 注意：api 的 baseURL 已是 /api，URL 用相对路径（/reports/...），
    // 写 /api/reports/... 会变成 /api/api/... 导致 404 空文件
    const res = await api.get(
      `reports/file?name=${encodeURIComponent(name.split(/[\\/]/).pop())}&download=1`,
      { responseType: 'blob' }
    )
    const url = URL.createObjectURL(res.data)
    const a = document.createElement('a')
    a.href = url
    a.download = name.split(/[\\/]/).pop()
    document.body.appendChild(a)
    a.click()
    document.body.removeChild(a)
    setTimeout(() => URL.revokeObjectURL(url), 2000)
  } catch (e) {
    ElMessage.error('报告下载失败: ' + (e?.message || ''))
  }
}

const currentReport = computed(() => (currentTask.value && currentTask.value.report) || { md: '', html: '' })
const hasReport = computed(() => !!currentReport.value.md || !!currentReport.value.html)

// ---------- 终端状态 ----------
const terminalRef = ref(null)
const paused = ref(false)
const statusText = ref('IDLE')

// 状态徽章样式映射（IDLE=灰 / STOPPING=橙 / 其他=绿脉冲）
const statusClass = computed(() => {
  if (statusText.value === 'IDLE') return 'idle'
  if (statusText.value === 'STOPPING') return 'stopping'
  return 'live'
})

function onMission(payload) {
  if (!payload) return
  // 记录该任务在列表中的旧状态（用于完成/失败通知判断）
  let oldRunning = null
  if (payload.task_id) {
    const idx = missions.value.findIndex((m) => m.task_id === payload.task_id)
    if (idx >= 0) {
      oldRunning = missions.value[idx].running
      missions.value[idx] = { ...missions.value[idx], ...payload }
    } else {
      missions.value.unshift(payload)
    }
  }
  // 完成/失败/停止通知（任意任务，不限于当前聚焦）
  if (!Object.prototype.hasOwnProperty.call(payload, 'running')) return
  const wasRunning = oldRunning !== null ? oldRunning : appStore.mission.running
  if (wasRunning && !payload.running && payload.status === 'completed') {
    ElNotification({ title: '✅ 任务完成', message: `任务 #${payload.task_id} ${payload.target || ''} 已完成，可查看报告`, type: 'success', duration: 8000 })
  } else if (wasRunning && !payload.running && payload.status === 'failed') {
    ElNotification({ title: '❌ 任务失败', message: `任务 #${payload.task_id} ${payload.last_error || ''}`, type: 'error', duration: 10000 })
  } else if (wasRunning && !payload.running && ['idle', 'stopped'].includes(payload.status)) {
    if (payload.stop_reason?.kind === 'budget') {
      ElNotification({ title: '达到手动设置的限制', message: payload.stop_reason.message, type: 'warning', duration: 12000 })
    } else {
      ElNotification({ title: '⏹ 任务已停止', message: `任务 #${payload.task_id} ${payload.target || ''} 已停止`, type: 'warning', duration: 6000 })
    }
  }
  // 更新全局最近状态（Dashboard 用）
  appStore.updateMission(payload)
  // 界面状态（终端灯/状态条）仅当前聚焦任务更新
  if (!currentTaskId.value || payload.task_id === currentTaskId.value) {
    // stopping 优先于 running（停止请求后 worker 仍在跑当前轮，running 仍为 true）
    if (payload.status === 'stopping') statusText.value = 'STOPPING'
    else if (payload.running) statusText.value = '● LIVE'
    else if (payload.status === 'completed') statusText.value = 'COMPLETED'
    else if (payload.status === 'failed') statusText.value = 'FAILED'
    else if (payload.stop_reason?.kind === 'budget') statusText.value = 'LIMIT REACHED'
    else statusText.value = 'IDLE'
    if (!payload.running && ['completed', 'failed', 'stopped'].includes(payload.status)) {
      loadTaskAssets()
    }
  }
}

function togglePause() {
  paused.value = !paused.value
  statusText.value = paused.value ? 'LOG PAUSED' : currentTask.value && currentTask.value.running ? 'LIVE' : 'IDLE'
}

function clearTerminal() {
  if (terminalRef.value) terminalRef.value.clear()
}

// ---------- 插话 ----------
const interruptDrafts = ref({})
const interruptText = computed({ get: () => interruptDrafts.value[currentTaskId.value] || '', set: value => { interruptDrafts.value[currentTaskId.value] = value } })
const interruptSending = ref(false)
const interruptNotice = ref('')
watch(currentTaskId, () => { interruptNotice.value = '' })

async function sendInterrupt() {
  const text = interruptText.value.trim()
  if (!text || interruptSending.value) return
  const tid = currentTaskId.value
  if (!tid) {
    ElMessage.warning('请先选择任务（运行中插话 / 已停止则视为继续）')
    return
  }
  interruptSending.value = true
  try {
    const res = await missionApi.taskInput(tid, text)
    if ((interruptDrafts.value[tid] || '').trim() === text) interruptDrafts.value[tid] = ''
    if (currentTaskId.value === tid) interruptNotice.value = '已提交'
    if (res.data.mode === 'continue' && res.data.task) {
      // 已停止 → 自动继续
      appStore.updateMission(res.data.task)
      onMission(res.data.task)
      if (res.data.task.task_id && currentTaskId.value === tid) {
        currentTaskId.value = res.data.task.task_id
        appStore.currentTaskId = res.data.task.task_id
      }
      ElMessage.success('任务已继续，需求将在下一检查点处理')
    } else {
      ElMessage.success('已插入需求，主线将在下一检查点读取')
    }
  } catch (e) {
    /* 拦截器已提示 */
  } finally {
    interruptSending.value = false
  }
}

// ---------- 任务状态（由 Terminal 的 WebSocket mission 事件实时驱动） ----------
// 进入页面时一次性拉取初始状态；之后所有状态更新来自 /ws/logs 的 mission 事件
async function pollMissionStatus() {
  if (currentTaskId.value) {
    await pollCurrentStatus()
  } else {
    // 首次无聚焦任务：拉默认状态
    try {
      const res = await missionApi.status()
      onMission(res.data)
    } catch (e) {
      /* ignore */
    }
  }
}

// 切换任务时刷新图谱资产
watch(
  () => currentTaskId.value,
  () => {
    loadTaskAssets()
  }
)

// 切到"进度与资产图谱"tab 时刷新资产（任务运行中资产持续累积）
watch(activeRightTab, (v) => {
  if (v === 'graph') loadTaskAssets()
  if (v === 'reviews') loadMissions()
})

onMounted(async () => {
  await Promise.all([loadProjects(), loadScenes(), loadMissions()])
})

// keep-alive 下从历史会话"恢复"跳转过来时，激活时预填目标/续跑上下文并刷新任务列表
onActivated(() => {
  applyResumeTarget()
  loadMissions()
})
</script>

<style scoped>
.right-tabs :deep(#pane-reviews) { display: block; overflow-y: auto; }
.task-composer { padding: 12px; border-top: 1px solid var(--el-border-color-light); flex-shrink: 0; }
.completion-mode { margin-bottom: 8px; display: flex; flex-wrap: nowrap; }
.unit-limit-field { grid-column: 1 / -1; }
.scope-section { margin: 10px 0; font-size: 12px; line-height: 1.8; overflow-wrap: anywhere; }
.scope-section strong { display: block; color: var(--el-text-color-primary); margin-bottom: 4px; }
.composer-heading { display: flex; align-items: center; flex-wrap: wrap; gap: 10px; font-size: 13px; margin-bottom: 8px; }
.composer-target { color: var(--el-text-color-secondary); font-size: 12px; }
.composer-notice { margin-left: auto; font-size: 12px; color: var(--el-color-success); }
.composer-input { display: flex; align-items: flex-end; gap: 10px; }
.composer-input .el-textarea { flex: 1; min-width: 0; }
@media (max-width: 600px) { .composer-input { flex-wrap: wrap; } .composer-input .el-textarea { flex-basis: 100%; } .composer-input .el-button { margin-left: auto; } }
.mission-view {
  display: flex;
  flex-direction: column;
  gap: 14px;
  height: 100%;
}

/* 主布局 */
.mission-main {
  display: flex;
  gap: 14px;
  flex: 1;
  min-height: 0;
}

/* 任务切换条（多任务） */
.task-switcher {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 8px 14px;
  background: var(--el-bg-color);
  border: 1px solid var(--el-border-color-light);
  border-radius: 10px;
  flex-shrink: 0;
}
.ts-left {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
}
.ts-label {
  font-size: 13px;
  font-weight: 700;
  white-space: nowrap;
}
.ts-opt {
  display: inline-flex;
  align-items: center;
  gap: 8px;
}
.ts-opt .pulse-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: #10b981;
  animation: pulse 1.2s infinite;
  flex-shrink: 0;
}
.ts-right {
  display: flex;
  align-items: center;
  gap: 8px;
}
.ts-status {
  font-size: 12px;
  font-weight: 700;
  letter-spacing: 0.06em;
  padding: 3px 12px;
  border-radius: 999px;
}
.ts-running { color: #059669; background: rgba(16, 185, 129, 0.12); border: 1px solid rgba(16, 185, 129, 0.35); }
.ts-completed { color: #0284c7; background: rgba(14, 165, 233, 0.1); border: 1px solid rgba(14, 165, 233, 0.35); }
.ts-failed { color: #dc2626; background: rgba(220, 38, 38, 0.08); border: 1px solid rgba(220, 38, 38, 0.35); }
.ts-stopping, .ts-stopped { color: #b45309; background: rgba(245, 158, 11, 0.1); border: 1px solid rgba(245, 158, 11, 0.35); }
.ts-idle { color: var(--el-text-color-secondary); background: var(--el-fill-color-light); border: 1px solid var(--el-border-color-light); }

.control-card {
  width: 320px;
  flex-shrink: 0;
  border-radius: 10px;
  background: var(--el-bg-color);
  border: 1px solid var(--el-border-color-light);
  overflow: hidden;
  display: flex;
  flex-direction: column;
  min-height: 0;
}
.left-tabs {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
  padding: 0 10px;
}
.left-tabs :deep(.el-tabs__header) {
  margin-bottom: 0;
}
.left-tabs :deep(.el-tabs__content) {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  overflow-x: hidden;
}
.left-tabs :deep(.el-tab-pane) {
  height: 100%;
}
.card-header {
  display: flex;
  align-items: center;
  gap: 8px;
  font-weight: 700;
}

.field-label {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}

.two-col {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 10px;
}

.field-tip {
  font-size: 11px;
  color: var(--el-text-color-secondary);
  line-height: 1.4;
  margin-top: 2px;
}

/* START / STOP：水平并排、等宽等高、完全对齐 */
.ctrl-btns {
  display: flex;
  gap: 10px;
}
.ctrl-btns :deep(.el-button) {
  flex: 1;
  height: 44px;
  margin: 0;
  border: none;
  border-radius: 8px;
  font-size: 14px;
  font-weight: 700;
  letter-spacing: 0.06em;
  box-sizing: border-box;
  display: inline-flex;
  align-items: center;
  justify-content: center;
}
.ctrl-btns :deep(.el-button--primary) {
  background: linear-gradient(120deg, #059669, #10b981);
  color: #fff;
}
.ctrl-btns :deep(.el-button--danger) {
  background: #dc2626;
  color: #fff;
}
.ctrl-btns :deep(.el-button.is-disabled) {
  color: var(--el-text-color-placeholder) !important;
  background: var(--el-disabled-bg-color) !important;
}
.ctrl-btns :deep(.el-button.is-loading) {
  opacity: 0.7;
  cursor: not-allowed;
  pointer-events: none;
}

.artifacts {
  margin-top: 16px;
  padding-top: 14px;
  border-top: 1px solid var(--el-border-color-light);
  min-width: 0;
}
.artifacts-title {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
  font-weight: 700;
  margin-bottom: 10px;
}
.artifact-btns {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 8px;
  min-width: 0;
}
.artifact-btn {
  width: 100%;
  min-width: 0;
  padding: 8px 4px;
  font-size: 12.5px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.err-alert {
  margin-top: 12px;
}

.resume-alert {
  margin-top: 12px;
}
.resume-alert :deep(.el-alert__title) {
  display: flex;
  align-items: center;
}
.continue-btn {
  width: 100%;
  height: 40px;
  margin-top: 10px;
  font-weight: 700;
  border-radius: 8px;
}

/* 终端区：全链路 flex-grow 撑满（不依赖百分比高度链） */
.terminal-wrap {
  flex: 1;
  min-width: 0;
  min-height: 0;
  display: flex;
  flex-direction: column;
  background: var(--el-bg-color);
  border: 1px solid var(--el-border-color-light);
  border-radius: 10px;
  overflow: hidden;
}
.right-tabs {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
  padding: 0 12px;
}
.right-tabs :deep(.el-tabs__header) {
  margin-bottom: 0;
  flex-shrink: 0;
}
.right-tabs :deep(.el-tabs__content) {
  flex: 1;
  min-height: 0;
  display: flex;
  overflow: hidden;
}
.right-tabs :deep(.el-tab-pane) {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}
.terminal-body-wrap {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
}
.terminal-body-wrap :deep(.terminal-root) {
  border-radius: 0;
  flex: 1;
}

/* 任务列表（左侧 tab） */
.task-list-wrap {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 8px 0;
}
.task-item {
  padding: 10px 12px;
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 8px;
  cursor: pointer;
  transition: border-color 0.15s, background 0.15s;
}
.task-item:hover {
  border-color: var(--el-color-primary-light-5);
}
.task-item.active {
  border-color: var(--el-color-primary);
  background: var(--el-color-primary-light-9);
}
.task-item-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.task-item-id {
  font-weight: 700;
  font-size: 13px;
  font-family: 'JetBrains Mono', Consolas, monospace;
}
.task-item-status {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 11px;
  font-weight: 700;
  padding: 1px 8px;
  border-radius: 999px;
}
.task-item-status .pulse-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: #10b981;
  animation: pulse 1.2s infinite;
}
.task-item-target {
  font-size: 12.5px;
  color: var(--el-text-color-regular);
  margin-top: 4px;
  word-break: break-all;
  font-family: 'JetBrains Mono', Consolas, monospace;
}
.task-item-meta {
  font-size: 11px;
  color: var(--el-text-color-secondary);
  margin-top: 2px;
}
.task-item-actions {
  display: flex;
  justify-content: flex-end;
  gap: 6px;
  margin-top: 8px;
  padding-top: 8px;
  border-top: 1px solid var(--el-border-color-lighter);
}

/* 进度与图谱 tab */
.graph-tab {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
  padding: 12px 4px;
  overflow-y: auto;
}
.progress-info {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 8px;
}
.pi-label {
  font-weight: 700;
  font-size: 13px;
}
.pi-target {
  font-size: 12px;
  color: var(--el-text-color-secondary);
  font-family: 'JetBrains Mono', Consolas, monospace;
}
.pi-progress {
  font-size: 12px;
  color: var(--el-color-success);
  background: var(--el-color-success-light-9);
  border: 1px solid var(--el-color-success-light-5);
  border-radius: 8px;
  padding: 1px 8px;
  max-width: 480px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.progress-bar {
  margin-bottom: 12px;
}
.progress-text {
  font-size: 12px;
  color: var(--el-text-color-regular);
}
.progress-empty {
  color: var(--el-text-color-secondary);
  font-size: 13px;
  padding: 20px 0;
}
.graph-assets {
  flex: 1;
  min-height: 340px;
}
.terminal-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 8px 14px;
  border-bottom: 1px solid var(--el-border-color-light);
  flex-shrink: 0; /* 终端内容超高时不压缩头部（状态/轮次/暂停按钮保持可见） */
}
.th-left {
  display: flex;
  align-items: center;
  gap: 8px;
}
.th-title {
  font-weight: 700;
  font-family: 'JetBrains Mono', Consolas, monospace;
}
.th-sub {
  font-size: 11px;
  color: var(--el-text-color-secondary);
}
.th-right {
  display: flex;
  align-items: center;
  gap: 8px;
}
.th-status {
  font-size: 11px;
  font-weight: 700;
  letter-spacing: 0.08em;
}
.th-status.live {
  color: #059669;
  animation: pulse 1.2s infinite;
}
.th-status.stopping {
  color: #b45309;
  animation: pulse 1.2s infinite;
}
.th-status.idle {
  color: var(--el-text-color-secondary);
}
.th-round {
  font-size: 11px;
  font-weight: 700;
  color: var(--el-color-primary);
  background: var(--el-color-primary-light-9);
  border: 1px solid var(--el-color-primary-light-5);
  border-radius: 10px;
  padding: 1px 8px;
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}
.th-progress {
  font-size: 11px;
  color: var(--el-color-success);
  background: var(--el-color-success-light-9);
  border: 1px solid var(--el-color-success-light-5);
  border-radius: 10px;
  padding: 1px 8px;
  max-width: 260px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

@media (max-width: 900px) {
  .mission-main { flex-direction: column; overflow-y: auto; }
  .control-card { width: 100%; max-height: 320px; }
  .terminal-wrap { flex: 1 0 560px; min-height: 560px; }
  .terminal-header, .th-left, .th-right { flex-wrap: wrap; }
  .th-sub { display: none; }
  .th-progress { max-width: 180px; }
}

@keyframes pulse {
  0%, 100% { opacity: 1; }
  50% { opacity: 0.35; }
}
</style>
