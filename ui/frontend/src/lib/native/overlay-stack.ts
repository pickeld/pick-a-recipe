import { isNativeApp } from './app-mode.ts'
import { post } from './bridge.ts'

type Entry = { close: () => void; transient: boolean }

const stack: Entry[] = []

function report(open: boolean): void {
  if (isNativeApp()) post('app', 'overlayState', { open })
}

/** Registers an open overlay; the returned release is idempotent. `transient` marks menus that close on navigation. */
export function pushOverlay(close: () => void, { transient = false }: { transient?: boolean } = {}): () => void {
  const entry: Entry = { close, transient }
  stack.push(entry)
  if (stack.length === 1) report(true)
  return () => {
    const index = stack.indexOf(entry)
    if (index < 0) return
    stack.splice(index, 1)
    if (stack.length === 0) report(false)
  }
}

/** Asks the top overlay to close. It stays registered until its UI releases it. */
export function closeTopOverlay(): boolean {
  const top = stack.at(-1)
  top?.close()
  return top !== undefined
}

export function closeTransientOverlays(): void {
  for (const entry of stack.filter((e) => e.transient).reverse()) entry.close()
}

export function overlayDepth(): number {
  return stack.length
}
