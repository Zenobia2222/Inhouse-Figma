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
