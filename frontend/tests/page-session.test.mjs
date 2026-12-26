import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import ts from 'typescript'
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

// Exercise the actual component callbacks with controlled API responses and state setters.
function callback(file, name, scope) {
  const path = 'src/' + file + '.tsx'
  const tree = ts.createSourceFile(path, readFileSync(path, 'utf8'), ts.ScriptTarget.Latest)
  function find(node) {
    if (ts.isVariableDeclaration(node) && node.name.getText(tree) === name) return node.initializer
    return ts.forEachChild(node, find)
  }
  const expression = find(tree).getText(tree)
  const { outputText } = ts.transpileModule('const handler = ' + expression, {
    compilerOptions: { target: ts.ScriptTarget.ES2022 },
  })
  return Function(...Object.keys(scope), outputText + '\nreturn handler')(...Object.values(scope))
}

test('late V1 summary cannot overwrite another page’s V1', async () => {
  const pageSession = createPageSessionGuard()
  let versions = [{ version_num: 1, commit_message: 'B' }]
  const update = callback('App', 'handleUpdateCommitMessage', {
    pageSession, effectivePageId: 'A', commitOverridesRef: { current: new Map() },
    api: { updatePageVersionCommitMessage: async () => ({ version_num: 1, commit_message: 'A' }) },
    setVersions: fn => { versions = fn(versions) }, toast() {},
  })
  const pending = update(1, 'A')
  pageSession.advance()
  await pending
  assert.equal(versions[0].commit_message, 'B')
})

for (const source of ['import', 'patch']) {
  test(source + ' updates only the project after navigation, even on return', async () => {
    const pageSession = createPageSessionGuard()
    const effects = []
    let projects = [{ id: 'p' }]
    const res = { project: { id: 'p', current_version: 2 }, page: { id: 'A' }, version: { version_num: 2 } }
    const apply = callback('App', 'applySavedVersion', {
      pageSession, effectivePageId: 'A', activeProjectId: 'p',
      setProjects: fn => { projects = fn(projects) },
      setImportModalOpen: open => effects.push(open),
      setVersions: fn => effects.push(fn([])),
      setSelectedVersion: v => effects.push(v),
      loadVersionPreview: (...args) => effects.push(args), toast() {},
    })
    const token = pageSession.current()
    pageSession.advance()
    pageSession.advance()
    await apply(res, token, source)
    assert.equal(projects[0], res.project)
    await apply({ ...res, page: { id: 'B' } }, pageSession.current(), source)
    assert.deepEqual(effects, [])
    await apply(res, pageSession.current(), source)
    assert.deepEqual(effects, [...(source === 'import' ? [false] : []), [res.version], 2, ['A', 2]])
  })
}

test('late visual save forwards the original token without clearing the new canvas', async () => {
  const pageSession = createPageSessionGuard()
  const token = pageSession.current()
  const project = { id: 'p' }
  const activePage = { id: 'A' }
  const res = { project, page: activePage }
  const calls = []
  const save = callback('components/PreviewCanvas', 'handleSaveVisualPatches', {
    pageSession, project, activePage, selectedVersion: 1, pendingPatches: [{}], savingPatches: false,
    api: { applyPageVisualPatch: async () => res },
    setSavingPatches: value => calls.push(value), setVisualEditError: value => calls.push(value),
    onVisualPatched: (...args) => calls.push(args),
  })
  const pending = save()
  pageSession.advance()
  assert.equal(await pending, false)
  assert.deepEqual(calls, [true, null, [res, token]])
})

for (const name of ['handleSend', 'handleTempRefFile']) {
  test(name + ' finally preserves the new page’s busy flag and file input', async () => {
    const pageSession = createPageSessionGuard()
    const tempRefInputRef = { current: { value: 'new.png' } }
    const flags = []
    const handler = callback('components/ChatTracePane', name, {
      pageSession, tempRefInputRef, project: {}, isRunning: false, submitting: false,
      isUploadingAnyRef: false, needsFlowSource: false, promptDraft: 'draft', genMode: 'create',
      visionEnabled: false, hasExistingVersion: false, isFlowPage: false, activeMasterGoBundle: null,
      setSubmitting: value => flags.push(value), setUploadingTempRef: value => flags.push(value),
      setInspectorTab() {}, setDesignMenuOpen() {}, async onSubmitPrompt() {}, async onUploadTempReference() {},
    })
    const file = { type: 'image/png', size: 1 }
    const pending = handler(file)
    pageSession.advance()
    await pending
    assert.deepEqual(flags, [true])
    assert.equal(tempRefInputRef.current.value, 'new.png')
    await handler(file)
    assert.deepEqual(flags, [true, true, false])
  })
}
