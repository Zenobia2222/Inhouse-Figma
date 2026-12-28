import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import ts from 'typescript'
import { test } from 'node:test'
import { build } from 'esbuild'

const bundled = await build({
  entryPoints: ['src/utils/pageSession.ts'],
  bundle: true, write: false, platform: 'node', format: 'esm',
})
const { createPageSessionGuard, mergeProjectPageUpdate } = await import(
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
    if (ts.isJsxSelfClosingElement(node) && node.tagName.getText(tree) === 'HtmlStudioHost') {
      return node.attributes.properties.find(prop => prop.name.getText(tree) === name)?.initializer.expression
    }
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

test('HtmlStudioHost upload only invokes AppModalsHost reload in the original session', async () => {
  const designs = { pageSession: createPageSessionGuard() }
  const calls = []
  let stream = 'A'
  const modal = {
    designs, activeProjectId: 'p', activePage: { id: 'A' },
    loadPageState(project, page) {
      calls.push([project, page])
      stream = null
    },
  }
  const upload = callback('components/HtmlStudioHost', 'upload', {
    pageSession: callback('components/AppModalsHost', 'pageSession', modal),
    onImported: callback('components/AppModalsHost', 'onImported', modal),
    pageId: 'A', picked: [], entry: 'index.html',
    api: { uploadHtmlVersion: async () => ({ version_num: 5 }) },
    setOpenVersion: v => calls.push(v), setBusy() {}, setError(error) { assert.equal(error, null) },
  })
  await upload()
  assert.deepEqual(calls, [5, ['p', 'A']])
  calls.length = 0
  const pending = upload()
  designs.pageSession.advance()
  stream = 'B'
  await pending
  assert.equal(stream, 'B')
  assert.deepEqual(calls, [])
})

const pageA = { id: 'A', project_id: 'p', page_type: 'screen', current_version: 3, baseline_version: 3 }
const pageB = { ...pageA, id: 'B', current_version: 5, is_running: true, active_run_id: 'run-B' }
const project = { id: 'p', pages: [pageA, pageB], current_version: 3, baseline_version: 3, updated_at: '03' }

function response(num) {
  const page = { ...pageA, current_version: num, baseline_version: num }
  const oldB = { ...pageB, current_version: 4, is_running: false, active_run_id: null }
  return {
    project: { ...project, pages: [page, oldB], updated_at: '0' + num },
    page, version: { version_num: num, page_id: 'A' },
  }
}

function savedVersionHarness() {
  const pageSession = createPageSessionGuard()
  const effects = []
  const projectsRef = { current: [project] }
  const setProjects = callback('App', 'setProjects', { projectsRef, renderProjects() {}, useCallback: fn => fn })
  const apply = callback('App', 'applySavedVersion', {
    pageSession, effectivePageId: 'A', activeProjectId: 'p', projectsRef, setProjects, mergeProjectPageUpdate,
    setImportModalOpen: open => effects.push(open),
    setVersions: fn => effects.push(fn([])),
    setSelectedVersion: v => effects.push(v),
    loadVersionPreview: (...args) => effects.push(args), toast() {},
  })
  return { pageSession, projectsRef, effects, apply }
}

for (const source of ['import', 'patch']) {
  test(source + ' after navigation merges A without touching running B or the new session', async () => {
    const { pageSession, projectsRef, effects, apply } = savedVersionHarness()
    const token = pageSession.current()
    pageSession.advance()
    const res = response(4)
    await apply(res, token, source)
    const [updated] = projectsRef.current
    assert.equal(updated.pages[0], res.page)
    assert.equal(updated.pages[1], pageB)
    assert.equal(updated.active_run_id, 'run-B')
    assert.deepEqual(effects, [])
    await apply({ ...res, page: pageB }, pageSession.current(), source)
    assert.deepEqual(effects, [])
  })

  for (const navigate of [false, true]) {
    test(source + ' ignores late V4 after V5 ' + (navigate ? 'across A → B → A' : 'in the same session'), async () => {
      const { pageSession, projectsRef, effects, apply } = savedVersionHarness()
      const old = pageSession.current()
      if (navigate) {
        pageSession.advance()
        pageSession.advance()
      }
      const latest = response(5)
      const first = apply(latest, pageSession.current(), source)
      const accepted = projectsRef.current
      await Promise.all([first, apply(response(4), old, source)])
      assert.equal(projectsRef.current, accepted)
      assert.equal(accepted[0].pages[0], latest.page)
      assert.equal(accepted[0].current_version, 5)
      assert.equal(accepted[0].baseline_version, 5)
      assert.equal(accepted[0].updated_at, '05')
      assert.deepEqual(effects, [...(source === 'import' ? [false] : []), [latest.version], 5, ['A', 5]])
    })
  }
}

test('baseline and run updates preserve sibling state and allow an explicit older baseline', async () => {
  const projectsRef = { current: [project] }
  const setProjects = callback('App', 'setProjects', { projectsRef, renderProjects() {}, useCallback: fn => fn })
  const scope = { setProjects, mergeProjectPageUpdate }
  callback('App', 'markRunStarted', scope)('p', 'B', 'retry')
  const running = projectsRef.current[0].pages[1]
  assert.equal(running.active_run_id, 'retry')
  await callback('App', 'handleSetBaseline', {
    ...scope, effectivePageId: 'A', toast() {},
    api: { setPageBaseline: async () => ({ ...pageA, baseline_version: 1 }) },
  })(1)
  assert.equal(projectsRef.current[0].baseline_version, 1)
  assert.equal(projectsRef.current[0].pages[1], running)
})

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


test('delete version merge lowers default page version while preserving sibling running state', () => {
  const pageA = {
    id: 'A', project_id: 'p', name: 'Page A', slug: 'page_1', page_type: 'screen', sort_order: 0,
    session_id: 'sA', current_version: 3, baseline_version: 3, pending_revert_note: null,
    is_running: false, active_run_id: null, created_at: '2026-01-01T00:00:00Z', updated_at: '2026-01-01T00:00:03Z',
  }
  const pageB = {
    id: 'B', project_id: 'p', name: 'Page B', slug: 'page_2', page_type: 'screen', sort_order: 1,
    session_id: 'sB', current_version: 5, baseline_version: 5, pending_revert_note: null,
    is_running: true, active_run_id: 'run_b', created_at: '2026-01-01T00:00:00Z', updated_at: '2026-01-01T00:00:05Z',
  }
  const projects = [{
    id: 'p', owner_ldap: 'u', name: 'Proj', session_id: 'sA',
    current_version: 3, baseline_version: 3, pending_revert_note: null,
    is_running: true, active_run_id: 'run_b', pages: [pageA, pageB],
    created_at: '2026-01-01T00:00:00Z', updated_at: '2026-01-01T00:00:05Z',
  }]
  const updatedA = { ...pageA, current_version: 2, baseline_version: 2, updated_at: '2026-01-01T00:00:06Z' }
  const next = mergeProjectPageUpdate(projects, 'p', updatedA, { monotonicVersion: false })
  assert.equal(next[0].current_version, 2)
  assert.equal(next[0].baseline_version, 2)
  assert.equal(next[0].pages[0].current_version, 2)
  assert.equal(next[0].pages[1].current_version, 5)
  assert.equal(next[0].pages[1].is_running, true)
  assert.equal(next[0].is_running, true)
  assert.equal(next[0].active_run_id, 'run_b')
})
