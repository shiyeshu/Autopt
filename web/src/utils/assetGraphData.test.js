import assert from 'node:assert/strict'
import test from 'node:test'
import { buildAssetGraph } from './assetGraphData.js'

test('asset graph excludes URL paths and links only observed hosts and ports', () => {
  const assets = [
    { asset_type: 'domain', value: 'example.test' },
    { asset_type: 'ip', value: '192.0.2.1', detail: JSON.stringify({ related_domain: 'example.test' }) },
    { asset_type: 'port', value: '443/tcp', detail: JSON.stringify({ host: '192.0.2.1' }) },
    { asset_type: 'port', value: '443/tcp', detail: JSON.stringify({ host: 'example.test' }) },
    ...Array.from({ length: 500 }, (_, i) => ({ asset_type: 'url', value: `https://example.test/path/${i}` })),
  ]
  const graph = buildAssetGraph(assets)
  assert.equal(graph.nodes.length, 4)
  assert.equal(graph.edges.length, 3)
  assert.equal(new Set(graph.nodes.map(node => node.id)).size, 4)
  assert.ok(graph.nodes.every(node => node.assetType !== 'url'))
  assert.deepEqual(buildAssetGraph(assets.filter(asset => asset.asset_type === 'url')), { nodes: [], edges: [] })
})
