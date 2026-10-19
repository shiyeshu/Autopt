<template>
  <div class="graph-wrap">
    <div v-if="!graphData.nodes.length" class="graph-empty">
      <el-empty description="暂无资产，任务运行中会自动积累" :image-size="70" />
    </div>
    <div v-show="graphData.nodes.length" ref="chartRef" class="graph-chart"></div>
    <el-dialog v-model="detailVisible" title="资产证据" width="min(720px,90vw)">
      <div v-if="selectedAsset">
        <p>{{ selectedAsset.value }}</p>
        <p>来源：{{ selectedAsset.source || '历史数据' }}</p>
        <pre style="white-space:pre-wrap;overflow-wrap:anywhere">{{ selectedAsset.detail }}</pre>
        <el-button v-if="taskId && selectedAsset.source?.startsWith('evt_')" @click="loadEvidence">读取来源证据</el-button>
        <pre v-if="evidencePreview" style="max-height:360px;overflow:auto;white-space:pre-wrap;overflow-wrap:anywhere">{{ evidencePreview }}</pre>
      </div>
    </el-dialog>
  </div>
</template>

<script setup>
import { computed, ref, watch, onMounted, onBeforeUnmount, nextTick } from 'vue'
// ECharts 按需引入（减小 bundle）
import * as echarts from 'echarts/core'
import { GraphChart } from 'echarts/charts'
import { TooltipComponent, LegendComponent } from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'
import { settingsApi } from '../api'
import { buildAssetGraph, ASSET_TYPES, ASSET_COLORS as TYPE_COLORS, ASSET_LABELS as TYPE_LABELS } from '../utils/assetGraphData'
echarts.use([GraphChart, TooltipComponent, LegendComponent, CanvasRenderer])

const props = defineProps({
  assets: { type: Array, default: () => [] },
  taskId: { type: Number, default: null },
})

const chartRef = ref(null)
const detailVisible = ref(false)
const selectedAsset = ref(null)
const evidencePreview = ref('')
async function loadEvidence() {
  const { data } = await settingsApi.evidence(props.taskId, selectedAsset.value.source)
  evidencePreview.value = data.preview || data.event?.summary || '无预览'
}
let chart = null
let resizeObserver = null

const graphData = computed(() => buildAssetGraph(props.assets))

function render() {
  if (!chartRef.value || !chartRef.value.clientWidth) return
  if (!chart) {
    chart = echarts.init(chartRef.value)
    chart.on('click', (params) => {
      if (params.data?.asset) {
        selectedAsset.value = params.data.asset
        evidencePreview.value = ''
        detailVisible.value = true
      }
    })
  }
  const { nodes, edges } = graphData.value
  chart.setOption(
    {
      tooltip: {
        renderMode: 'richText',
        formatter: (p) => `${TYPE_LABELS[p.data.assetType] || ''}\n${p.name}`,
      },
      legend: {
        data: ASSET_TYPES.map(type => TYPE_LABELS[type]),
        bottom: 8,
        textStyle: { fontSize: 12, color: '#94a3b8' },
      },
      series: [
        {
          type: 'graph',
          layout: 'force',
          data: nodes,
          edges,
          roam: true,
          draggable: true,
          force: {
            repulsion: 180,
            edgeLength: 90,
            gravity: 0.08,
          },
          label: {
            show: true,
            position: 'bottom',
            fontSize: 10,
            color: '#94a3b8',
            formatter: (p) => (p.data.name.length > 18 ? p.data.name.slice(0, 18) + '…' : p.data.name),
          },
          lineStyle: { color: '#64748b', width: 1, curveness: 0.1, opacity: 0.45 },
          emphasis: { focus: 'adjacency', lineStyle: { width: 2 } },
          itemStyle: {
            color: (p) => TYPE_COLORS[p.data.assetType] || '#64748b',
          },
          categories: ASSET_TYPES.map(type => ({ name: TYPE_LABELS[type] })),
        },
      ],
    },
    true
  )
}

function resize() {
  chart && chart.resize()
}

// 容器尺寸变化（tab 切换 display:none→block、窗口缩放）时自动适配
function setupResizeObserver() {
  if (chartRef.value && typeof ResizeObserver !== 'undefined') {
    resizeObserver = new ResizeObserver(() => {
      // 容器可见（尺寸>0）时才 resize，避免 hidden 时 0 尺寸
      if (chartRef.value && chartRef.value.clientWidth > 0 && chartRef.value.clientHeight > 0) {
        resize()
        render()
      }
    })
    resizeObserver.observe(chartRef.value)
  }
}

watch(
  () => props.assets,
  async () => { await nextTick(); render() },
  { deep: true, flush: 'post' }
)

onMounted(() => {
  render()
  setupResizeObserver()
  window.addEventListener('resize', resize)
})

onBeforeUnmount(() => {
  window.removeEventListener('resize', resize)
  if (resizeObserver) resizeObserver.disconnect()
  if (chart) {
    chart.dispose()
    chart = null
  }
})
</script>

<style scoped>
.graph-wrap {
  height: 100%;
  min-height: 320px;
}
.graph-chart {
  width: 100%;
  height: 100%;
  min-height: 320px;
}
.graph-empty {
  display: flex;
  align-items: center;
  justify-content: center;
  height: 100%;
  min-height: 320px;
}
</style>
