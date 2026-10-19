export const ASSET_TYPES = ['ip', 'domain', 'port']
export const ASSET_COLORS = { ip: '#0ea5e9', domain: '#10b981', port: '#f59e0b' }
export const ASSET_LABELS = { ip: 'IP', domain: '域名', port: '端口' }

function detailOf(asset) {
  if (asset.detail && typeof asset.detail === 'object') return asset.detail
  try { return JSON.parse(asset.detail) || {} } catch (_) { return { host: asset.detail } }
}

export function buildAssetGraph(assets) {
  const nodes = [], edges = [], nodeMap = new Map(), edgeKeys = new Set()
  for (const asset of assets) {
    const type = asset.asset_type
    if (!ASSET_TYPES.includes(type) || !asset.value) continue
    const detail = detailOf(asset)
    const key = type === 'port' ? `${type}:${detail.host || ''}:${asset.value}` : `${type}:${asset.value}`
    if (nodeMap.has(key)) continue
    nodeMap.set(key, nodes.length)
    nodes.push({ id: key, name: asset.value, category: ASSET_TYPES.indexOf(type), assetType: type, asset,
      itemStyle: { color: ASSET_COLORS[type], borderColor: '#94a3b8', borderWidth: 1 },
      value: ASSET_LABELS[type], symbolSize: type === 'port' ? 26 : type === 'ip' ? 34 : 30 })
  }
  const connect = (source, key) => {
    const target = nodeMap.get(key), pair = `${source}:${target}`
    if (target === undefined || target === source || edgeKeys.has(pair)) return
    edgeKeys.add(pair)
    edges.push({ source, target })
  }
  nodes.forEach((node, index) => {
    const detail = detailOf(node.asset)
    if (node.assetType === 'port' && detail.host) {
      connect(index, nodeMap.has(`ip:${detail.host}`) ? `ip:${detail.host}` : `domain:${detail.host}`)
    }
    if (node.assetType === 'ip' && detail.related_domain) connect(index, `domain:${detail.related_domain}`)
  })
  return { nodes, edges }
}
