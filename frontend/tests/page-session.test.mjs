import assert from 'node:assert/strict'
import { test } from 'node:test'
import { build } from 'esbuild'

const bundled = await build({
  entryPoints: ['src/utils/pageSession.ts'],
  bundle: true, write: false, platform: 'node', format: 'esm',
})
const { createPageSessionGuard } = await import(
  'data:text/javascript;base64,' + Buffer.from(bundled.outputFiles[0].contents).toString('base64')
)

async function submit(session, state, response) {
  const token = session.current()
  const run = await response
  if (!session.isCurrent(token)) return
  state.draft = ''
  state.attachments = []
  state.stream = run
}

test('late submission preserves the new draft, attachments and SSE even after returning', async () => {
  const session = createPageSessionGuard()
  const state = {}
  const pending = submit(session, state, Promise.resolve('old'))
  session.advance()
  session.advance()
  Object.assign(state, { draft: 'new', attachments: ['image'], stream: 'new' })
  await pending
  assert.deepEqual(state, { draft: 'new', attachments: ['image'], stream: 'new' })
})

test('only uploads from the current page decrement the counter in finally', async () => {
  const session = createPageSessionGuard()
  let count = 0
  function upload() {
    const token = session.current()
    count++
    return Promise.resolve().finally(() => session.runIfCurrent(token, () => count--))
  }
  const old = upload()
  session.advance()
  count = 0
  const current = session.current()
  count++
  await old
  assert.equal(count, 1)
  session.runIfCurrent(current, () => count--)
  assert.equal(count, 0)
})

test('same-page submission clears the draft and attaches the run', async () => {
  const session = createPageSessionGuard()
  const state = { draft: 'draft', attachments: ['image'] }
  await submit(session, state, Promise.resolve('run'))
  assert.deepEqual(state, { draft: '', attachments: [], stream: 'run' })
})
