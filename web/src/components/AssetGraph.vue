<template>
  <div class="graph-wrap">
    <div v-if="!assets.length" class="graph-empty">
      <el-empty description="暂无资产，任务运行中会自动积累" :image-size="70" />
    </div>
    <div v-else ref="chartRef" class="graph-chart"></div>
  </div>
</template>

<script setup>
import { ref, watch, onMounted, onBeforeUnmount } from 'vue'
// ECharts 按需引入（减小 bundle）
import * as echarts from 'echarts/core'
import { GraphChart } from 'echarts/charts'
import { TooltipComponent, LegendComponent } from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'
echarts.use([GraphChart, TooltipComponent, LegendComponent, CanvasRenderer])

const props = defineProps({
  assets: { type: Array, default: () => [] },
})

const chartRef = ref(null)
let chart = null
let resizeObserver = null

const TYPE_COLORS = {
  ip: '#0ea5e9',
  domain: '#10b981',
  port: '#f59e0b',
  url: '#8b5cf6',
}

const TYPE_LABELS = {
  ip: 'IP',
  domain: '域名',
  port: '端口',
  url: 'URL',
}

// 从 URL 提取 host（ip 或域名）
function urlHost(url) {
  try {
    return new URL(url).hostname
  } catch (e) {
    const m = String(url).match(/https?:\/\/([^/:\s]+)/)
    return m ? m[1] : ''
  }
}

function buildGraph() {
  const nodes = []
  const edges = []
  const nodeMap = new Map()
  const types = ['ip', 'domain', 'port', 'url']

  // 节点：每种类型一批（同类型值去重）
  for (const type of types) {
    const seen = new Set()
    for (const a of props.assets) {
      if (a.asset_type !== type || seen.has(a.value)) continue
      seen.add(a.value)
      const name = a.value
      nodeMap.set(`${type}:${name}`, nodes.length)
      nodes.push({
        name,
        category: type,
        value: TYPE_LABELS[type],
        symbolSize: type === 'port' ? 26 : type === 'ip' ? 34 : 30,
      })
    }
  }

  // 边：URL → host（ip/域名 节点）
  for (const a of props.assets) {
    if (a.asset_type !== 'url') continue
    const host = urlHost(a.value)
    if (!host) continue
    const target = nodeMap.has(`ip:${host}`)
      ? nodeMap.get(`ip:${host}`)
      : nodeMap.has(`domain:${host}`)
        ? nodeMap.get(`domain:${host}`)
        : -1
    if (target >= 0 && nodeMap.has(`url:${a.value}`)) {
      edges.push({ source: nodeMap.get(`url:${a.value}`), target })
    }
  }

  // 端口关联：端口记录格式 "8080/tcp"，尝试关联到 ip/domain（通过 detail 字段存 host）
  for (const a of props.assets) {
    if (a.asset_type !== 'port') continue
    const host = a.detail // detail 存 host（port_probe 时写入）
    if (host && nodeMap.has(`ip:${host}`)) {
      const portName = a.value
      if (nodeMap.has(`port:${portName}`)) {
        edges.push({ source: nodeMap.get(`port:${portName}`), target: nodeMap.get(`ip:${host}`) })
      }
    }
  }

  return { nodes, edges }
}

function render() {
  if (!chartRef.value) return
  if (!chart) {
    chart = echarts.init(chartRef.value)
  }
  const { nodes, edges } = buildGraph()
  chart.setOption(
    {
      tooltip: {
        formatter: (p) => `<b>${TYPE_LABELS[p.data.category] || ''}</b><br/>${p.name}`,
      },
      legend: {
        data: ['IP', '域名', '端口', 'URL'],
        bottom: 8,
        textStyle: { fontSize: 12 },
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
            color: (p) => TYPE_COLORS[p.data.category] || '#64748b',
          },
          categories: [
            { name: 'IP' },
            { name: '域名' },
            { name: '端口' },
            { name: 'URL' },
          ],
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
      }
    })
    resizeObserver.observe(chartRef.value)
  }
}

watch(
  () => props.assets,
  () => render(),
  { deep: false }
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
