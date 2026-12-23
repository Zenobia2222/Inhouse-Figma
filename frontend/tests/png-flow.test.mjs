import assert from 'node:assert/strict'
import { test } from 'node:test'
import { build } from 'esbuild'

const bundled = await build({
  stdin: {
    contents: `export { api } from './src/api'
      export { showLegacySfs } from './src/documentFeatures'
      export { renderRequirements } from './src/utils/interactionRequirements'`,
    resolveDir: process.cwd(),
  },
  bundle: true, write: false, platform: 'node', format: 'esm',
})
const { api, showLegacySfs, renderRequirements } = await import(
  'data:text/javascript;base64,' + Buffer.from(bundled.outputFiles[0].contents).toString('base64')
)

function captureRequest(context, response = {}) {
  return context.mock.method(globalThis, 'fetch', async () => Response.json(response)).mock
}

for (const entry of ['createPageRun', 'createRun']) {
  test(`${entry} submits a single design even when given legacy fields`, async context => {
    const requests = captureRequest(context)
    const hash = 'a'.repeat(64)
    await api[entry]('screen', '生成', [], { reference_image_hash: hash, reference_image_hashes: ['b'.repeat(64)] })
    const body = JSON.parse(requests.calls[0].arguments[1].body)
    assert.equal(body.reference_image_hash, hash)
    assert.equal('reference_image_hashes' in body, false)
    assert.deepEqual([body.viewport_width, body.viewport_height], [1920, 1200])
  })
}

test('Flow combines source pages without sending designs', async context => {
  const requests = captureRequest(context)
  await api.createPageRun('flow', '联调', [], { source_page_ids: ['list', 'detail'] })
  const body = JSON.parse(requests.calls[0].arguments[1].body)
  assert.deepEqual(body.source_page_ids, ['list', 'detail'])
  assert.equal(body.reference_image_hash, null)
  assert.equal('reference_image_hashes' in body, false)
})

test('interaction summaries keep same-name controls separate without chat context', async context => {
  assert.equal(showLegacySfs, false)
  const rules = [
    { pf_id: 'list-save', control: '确认', trigger: '点击', detail: '打开详情' },
    { pf_id: 'detail-save', control: '确认', trigger: '点击', detail: '保存修改' },
  ]
  const requests = captureRequest(context, [
    { title: '详情', summary: '详情页操作', ids: [2] },
    { title: '列表', summary: '列表页操作', ids: [1] },
  ])
  const sections = await api.organizeRequirements('flow', rules, '按页整理', new AbortController().signal)
  const [path, options] = requests.calls[0].arguments
  assert.equal(path, '/api/pages/flow/interaction-sections')
  assert.deepEqual(JSON.parse(options.body), { rules, instruction: '按页整理' })
  const markdown = renderRequirements('联调', 2, rules, sections)
  assert.match(markdown, /画布版本 V2.*2 条交互规则/)
  assert.match(markdown, /列表页操作.*打开详情.*详情页操作.*保存修改/s)
})
