import type { Project, ProjectPage } from '../types'

export function pickDefaultPage(proj: Project | null, preferredPageId?: string | null): ProjectPage | null {
  if (!proj || !proj.pages || proj.pages.length === 0) return null
  if (preferredPageId) {
    const matched = proj.pages.find((pg) => pg.id === preferredPageId)
    if (matched) return matched
  }
  return proj.pages.find((pg) => pg.page_type === 'screen') || proj.pages[0]
}

export function createRequestCounter() {
  let id = 0
  return {
    current: () => id,
    next: () => ++id,
    isCurrent: (value: number) => value === id,
  }
}

export function createPageSessionGuard() {
  let session = Symbol()
  return {
    current: () => session,
    advance: () => (session = Symbol()),
    isCurrent: (token: symbol) => token === session,
    runIfCurrent(token: symbol, fn: () => void) {
      if (token === session) fn()
    },
  }
}

export function mergeProjectPageUpdate(
  projects: Project[],
  projectId: string,
  updatedPage: ProjectPage,
  { updatedAt = updatedPage.updated_at, monotonicVersion = true } = {},
): Project[] {
  const project = projects.find((item) => item.id === projectId)
  const current = project?.pages.find((page) => page.id === updatedPage.id)
  if (!project || !current || updatedPage.project_id !== projectId) return projects
  if (monotonicVersion && current.current_version > updatedPage.current_version) return projects

  const pages = project.pages.map((page) => page === current ? updatedPage : page)
  const running = pages.find((page) => page.is_running)
  const syncDefault = pickDefaultPage(project) === current &&
    (!monotonicVersion || project.current_version <= updatedPage.current_version)
  const next = {
    ...project,
    pages,
    is_running: Boolean(running),
    active_run_id: running?.active_run_id ?? null,
    ...(syncDefault && {
      current_version: updatedPage.current_version,
      baseline_version: updatedPage.baseline_version,
      updated_at: updatedAt > project.updated_at ? updatedAt : project.updated_at,
      session_id: updatedPage.session_id,
      pending_revert_note: updatedPage.pending_revert_note,
    }),
  }
  return projects.map((item) => item === project ? next : item)
}
