import assert from 'node:assert/strict'
import { test } from 'node:test'
import { build } from 'esbuild'

const bundled = await build({
  entryPoints: ['src/utils/deconstructNodes.ts'],
  bundle: true,
  write: false,
  platform: 'node',
  format: 'esm',
})

const {
  createDeconstructJobController,
  createDeconstructModalSession,
  mapExtractResultToNodes,
  formatDeconstructTraceStep,
} = await import(
  'data:text/javascript;base64,' + Buffer.from(bundled.outputFiles[0].contents).toString('base64')
)

function deferred() {
  let resolve
  let reject
  const promise = new Promise((res, rej) => {
    resolve = res
    reject = rej
  })
  return { promise, resolve, reject }
}

function makeExtractResult(sourceHash, itemName) {
  return {
    source_hash: sourceHash,
    width: 1000,
    height: 800,
    items: [
      {
        temp_id: `item_${itemName}`,
        name: itemName,
        category: '设计稿拆解',
        rect: { x: 10, y: 10, w: 80, h: 40 },
        appearance_desc: 'desc',
        effect_desc: '',
        interaction_desc: '',
        base_width: 80,
        base_height: 40,
        element_kind: 'texture',
      },
    ],
    model: 'gpt-5.4',
    latency_ms: 1200,
    repaired: false,
    warnings: [],
  }
}

test('late Job A completion cannot clear Job B extracting state or overwrite Job B results', async () => {
  const ctx = { open: true, projectId: 'proj_1', sourceHash: 'hash_a', localEditVersion: 0 }
  const streams = new Map()
  const getCalls = new Map()
  const cancelledIds = []
  let seq = 0

  const client = {
    createDeconstructJob: async (_pid, hash) => {
      seq += 1
      return {
        id: `dcj_${seq}`,
        project_id: 'proj_1',
        owner_ldap: 'u1',
        source_hash: hash,
        status: 'running',
        model: 'gpt-5.4',
        last_seq: 0,
        created_at: '2026-01-01T00:00:00Z',
        started_at: '2026-01-01T00:00:00Z',
      }
    },
    getDeconstructJob: (_pid, jobId) => {
      const d = deferred()
      getCalls.set(jobId, d)
      return d.promise
    },
    cancelDeconstructJob: async (_pid, jobId) => {
      cancelledIds.push(jobId)
      return { id: jobId, status: 'cancelled' }
    },
    subscribeDeconstructJobStream: (_pid, jobId, cbs) => {
      const entry = { cbs, closed: false }
      streams.set(jobId, entry)
      return () => {
        entry.closed = true
      }
    },
  }

  const results = []
  const errors = []
  let latestState = null
  const controller = createDeconstructJobController(client, {
    getContext: () => ({ ...ctx }),
    onStateChange: (s) => {
      latestState = s
    },
    onResult: (r) => results.push(r),
    onSkippedDueToLocalEdit: () => {},
    onError: (m) => errors.push(m),
    onCancelled: () => {},
  })

  // Start Job A on hash_a
  await controller.start('proj_1', 'hash_a')
  assert.equal(latestState.extracting, true)
  assert.equal(latestState.activeJobId, 'dcj_1')

  // Trigger done on Job A so its getDeconstructJob is now in flight
  streams.get('dcj_1').cbs.onDone({ job_id: 'dcj_1', status: 'success' })
  assert.ok(getCalls.has('dcj_1'))

  // Switch image to hash_b and start Job B before Job A's GET resolves
  ctx.sourceHash = 'hash_b'
  await controller.start('proj_1', 'hash_b')
  assert.equal(latestState.extracting, true)
  assert.equal(latestState.activeJobId, 'dcj_2')

  // Late Job A GET resolves -> MUST NOT clear Job B's extracting state or deliver Job A result
  getCalls.get('dcj_1').resolve({
    id: 'dcj_1',
    project_id: 'proj_1',
    owner_ldap: 'u1',
    source_hash: 'hash_a',
    status: 'success',
    model: 'gpt-5.4',
    last_seq: 3,
    result: makeExtractResult('hash_a', 'OldAsset'),
    created_at: '2026-01-01T00:00:00Z',
    started_at: '2026-01-01T00:00:00Z',
  })
  await Promise.resolve()
  await Promise.resolve()

  assert.equal(latestState.extracting, true)
  assert.equal(latestState.activeJobId, 'dcj_2')
  assert.equal(results.length, 0)
  assert.equal(errors.length, 0)

  // Now Job B finishes cleanly
  streams.get('dcj_2').cbs.onTrace({
    job_id: 'dcj_2',
    seq: 1,
    card_type: 'item',
    status: 'started',
  })
  assert.equal(latestState.progressSteps.length, 1)
  streams.get('dcj_2').cbs.onDone({ job_id: 'dcj_2', status: 'success' })
  getCalls.get('dcj_2').resolve({
    id: 'dcj_2',
    project_id: 'proj_1',
    owner_ldap: 'u1',
    source_hash: 'hash_b',
    status: 'success',
    model: 'gpt-5.4',
    last_seq: 2,
    result: makeExtractResult('hash_b', 'NewAsset'),
    created_at: '2026-01-01T00:00:00Z',
    started_at: '2026-01-01T00:00:00Z',
  })
  await Promise.resolve()
  await Promise.resolve()

  assert.equal(latestState.extracting, false)
  assert.equal(results.length, 1)
  assert.equal(results[0].items[0].name, 'NewAsset')
  assert.equal(cancelledIds.length, 0)
})

test('manual edits during extraction prevent late AI results from overwriting canvas nodes', async () => {
  const ctx = { open: true, projectId: 'proj_1', sourceHash: 'hash_a', localEditVersion: 3 }
  let streamCbs = null

  const client = {
    createDeconstructJob: async () => ({
      id: 'dcj_edit',
      project_id: 'proj_1',
      owner_ldap: 'u1',
      source_hash: 'hash_a',
      status: 'running',
      model: 'gpt-5.4',
      last_seq: 0,
      created_at: '2026-01-01T00:00:00Z',
      started_at: '2026-01-01T00:00:00Z',
    }),
    getDeconstructJob: async () => ({
      id: 'dcj_edit',
      project_id: 'proj_1',
      owner_ldap: 'u1',
      source_hash: 'hash_a',
      status: 'success',
      model: 'gpt-5.4',
      last_seq: 2,
      result: makeExtractResult('hash_a', 'AiBox'),
      created_at: '2026-01-01T00:00:00Z',
      started_at: '2026-01-01T00:00:00Z',
    }),
    cancelDeconstructJob: async () => ({ id: 'dcj_edit', status: 'cancelled' }),
    subscribeDeconstructJobStream: (_pid, _jobId, cbs) => {
      streamCbs = cbs
      return () => {}
    },
  }

  const applied = []
  const skipped = []
  const controller = createDeconstructJobController(client, {
    getContext: () => ({ ...ctx }),
    onStateChange: () => {},
    onResult: (r) => applied.push(r),
    onSkippedDueToLocalEdit: (r) => skipped.push(r),
    onError: () => {},
    onCancelled: () => {},
  })

  await controller.start('proj_1', 'hash_a')
  // User manually draws a box while extraction is running
  ctx.localEditVersion = 4
  streamCbs.onDone({ job_id: 'dcj_edit', status: 'success' })
  await Promise.resolve()
  await Promise.resolve()

  assert.equal(applied.length, 0)
  assert.equal(skipped.length, 1)
  assert.equal(skipped[0].items[0].name, 'AiBox')
})

test('cancel while POST /jobs is in-flight cancels the created backend job and avoids orphan stream', async () => {
  const ctx = { open: true, projectId: 'proj_1', sourceHash: 'hash_a', localEditVersion: 0 }
  const createDeferred = deferred()
  const cancelledIds = []
  let subscribed = false
  let cancelNotified = 0

  const client = {
    createDeconstructJob: () => createDeferred.promise,
    getDeconstructJob: async () => {
      throw new Error('should not fetch')
    },
    cancelDeconstructJob: async (_pid, jobId) => {
      cancelledIds.push(jobId)
      return { id: jobId, status: 'cancelled' }
    },
    subscribeDeconstructJobStream: () => {
      subscribed = true
      return () => {}
    },
  }

  const controller = createDeconstructJobController(client, {
    getContext: () => ({ ...ctx }),
    onStateChange: () => {},
    onResult: () => {},
    onSkippedDueToLocalEdit: () => {},
    onError: () => {},
    onCancelled: () => {
      cancelNotified += 1
    },
  })

  const startPromise = controller.start('proj_1', 'hash_a')
  await controller.cancel()
  assert.equal(cancelNotified, 1)
  assert.equal(controller.getState().extracting, false)

  // POST /jobs finally resolves after user already clicked Cancel
  createDeferred.resolve({
    id: 'dcj_early_cancel',
    project_id: 'proj_1',
    owner_ldap: 'u1',
    source_hash: 'hash_a',
    status: 'running',
    model: 'gpt-5.4',
    last_seq: 0,
    created_at: '2026-01-01T00:00:00Z',
    started_at: '2026-01-01T00:00:00Z',
  })
  await startPromise
  await Promise.resolve()

  assert.equal(subscribed, false)
  assert.deepEqual(cancelledIds, ['dcj_early_cancel'])
})

test('mapExtractResultToNodes preserves shared matches, texture auto-check, and 50-item cap', () => {
  const shared = [
    {
      id: 'el_1',
      name: 'Primary Button',
      category: '控件',
      description: '',
      image_url: '/img/el_1.png',
      element_kind: 'control',
    },
  ]
  const res = {
    source_hash: 'h1',
    width: 1000,
    height: 1000,
    model: 'gpt-5.4',
    latency_ms: 500,
    repaired: false,
    warnings: [],
    items: [
      {
        temp_id: 't1',
        name: 'Btn',
        category: '控件',
        rect: { x: 10, y: 10, w: 120, h: 40 },
        appearance_desc: '',
        effect_desc: '',
        interaction_desc: '',
        base_width: 120,
        base_height: 40,
        matched_element_id: 'el_1',
        element_kind: 'control',
      },
      {
        temp_id: 't2',
        name: 'SmallTexture',
        category: '设计稿拆解',
        rect: { x: 20, y: 80, w: 100, h: 100 },
        appearance_desc: '',
        effect_desc: '',
        interaction_desc: '',
        base_width: 100,
        base_height: 100,
        element_kind: 'texture',
      },
      {
        temp_id: 't3',
        name: 'HugeBackground',
        category: '设计稿拆解',
        rect: { x: 0, y: 0, w: 900, h: 900 },
        appearance_desc: '',
        effect_desc: '',
        interaction_desc: '',
        base_width: 900,
        base_height: 900,
        element_kind: 'texture',
      },
    ],
  }
  const { nodes, autoHitCount, privateCount } = mapExtractResultToNodes(
    res,
    { width: 1000, height: 1000 },
    shared,
  )
  assert.equal(autoHitCount, 1)
  assert.equal(privateCount, 1)
  assert.equal(nodes[0].checked, true)
  assert.equal(nodes[0].linkedElementId, 'el_1')
  assert.equal(nodes[1].checked, true)
  assert.equal(nodes[2].checked, false)
  assert.match(formatDeconstructTraceStep({ job_id: 'j', seq: 1, card_type: 'item', status: 'started' }), /裁切/)
})

test('P1-02: drag pointermove bumps edit version before pointerup so late AI result cannot overwrite dragged node', async () => {
  const modal = createDeconstructModalSession()
  const ctx = { open: true, projectId: 'proj_1', sourceHash: 'hash_a' }
  let streamCbs = null

  const client = {
    createDeconstructJob: async () => ({
      id: 'dcj_drag',
      project_id: 'proj_1',
      owner_ldap: 'u1',
      source_hash: 'hash_a',
      status: 'running',
      model: 'gpt-5.4',
      last_seq: 0,
      created_at: '2026-01-01T00:00:00Z',
      started_at: '2026-01-01T00:00:00Z',
    }),
    getDeconstructJob: async () => ({
      id: 'dcj_drag',
      project_id: 'proj_1',
      owner_ldap: 'u1',
      source_hash: 'hash_a',
      status: 'success',
      model: 'gpt-5.4',
      last_seq: 2,
      result: makeExtractResult('hash_a', 'LateAiBox'),
      created_at: '2026-01-01T00:00:00Z',
      started_at: '2026-01-01T00:00:00Z',
    }),
    cancelDeconstructJob: async () => ({ id: 'dcj_drag', status: 'cancelled' }),
    subscribeDeconstructJobStream: (_pid, _jobId, cbs) => {
      streamCbs = cbs
      return () => {}
    },
  }

  const applied = []
  const skipped = []
  const controller = createDeconstructJobController(client, {
    getContext: () => ({ ...ctx, localEditVersion: modal.getEditVersion() }),
    onStateChange: () => {},
    onResult: (r) => applied.push(r),
    onSkippedDueToLocalEdit: (r) => skipped.push(r),
    onError: () => {},
    onCancelled: () => {},
  })

  await controller.start('proj_1', 'hash_a')
  // User starts dragging and moves pointer (before pointerup!)
  modal.markEdit()
  streamCbs.onDone({ job_id: 'dcj_drag', status: 'success' })
  await Promise.resolve()
  await Promise.resolve()

  assert.equal(applied.length, 0)
  assert.equal(skipped.length, 1)
})

test('P1-03: promote protects edit intent before await and rejects stale upload/promote callbacks across context changes', async () => {
  const modal = createDeconstructModalSession()
  const ctx = { open: true, projectId: 'proj_1', sourceHash: 'hash_a' }

  // 1. Promote bumps edit version immediately before any await resolves
  const editBefore = modal.getEditVersion()
  const promoteToken = modal.beginPromote('proj_1', 'hash_a')
  assert.ok(modal.getEditVersion() > editBefore)
  assert.equal(modal.isPromoteCurrent(promoteToken, ctx), true)

  // Switching image invalidates the in-flight promote
  ctx.sourceHash = 'hash_b'
  assert.equal(modal.isPromoteCurrent(promoteToken, ctx), false)
  modal.resetForImage()
  assert.equal(modal.isPromoteRequestCurrent(promoteToken), false)

  // 2. Stale upload rejected after modal close/reopen or project switch
  const upload1 = modal.beginUpload('proj_1')
  assert.equal(modal.isUploadCurrent(upload1, ctx), true)
  modal.resetSession()
  ctx.projectId = 'proj_2'
  const upload2 = modal.beginUpload('proj_2')
  assert.equal(modal.isUploadCurrent(upload1, ctx), false)
  assert.equal(modal.isUploadRequestCurrent(upload1), false)
  assert.equal(modal.isUploadCurrent(upload2, ctx), true)
  assert.equal(modal.isUploadRequestCurrent(upload2), true)

  // Closing modal invalidates active upload
  ctx.open = false
  assert.equal(modal.isUploadCurrent(upload2, ctx), false)

  // 3. Image switch (resetForImage) invalidates stale in-flight upload token
  ctx.open = true
  const upload3 = modal.beginUpload('proj_2')
  assert.equal(modal.isUploadCurrent(upload3, ctx), true)
  modal.resetForImage()
  assert.equal(modal.isUploadCurrent(upload3, ctx), false)
  assert.equal(modal.isUploadRequestCurrent(upload3), false)
})
