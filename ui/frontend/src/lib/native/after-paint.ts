/** What [afterPaint] needs from the page; the real ones by default, fakes in tests. */
export interface PaintClock {
  hidden: () => boolean
  frame: (fn: () => void) => number
  cancelFrame: (id: number) => void
  later: (fn: () => void) => ReturnType<typeof setTimeout>
  cancelLater: (id: ReturnType<typeof setTimeout>) => void
}

const pageClock: PaintClock = {
  hidden: () => typeof document !== 'undefined' && document.visibilityState === 'hidden',
  frame: (fn) => requestAnimationFrame(fn),
  cancelFrame: (id) => cancelAnimationFrame(id),
  later: (fn) => setTimeout(fn, 0),
  cancelLater: (id) => clearTimeout(id),
}

/**
 * Runs [fn] once the current screen has painted, and returns a cancel. A hidden document
 * paints nothing and runs no animation frames: the app's standby WebView and off-screen
 * tabs would never report. There the next task stands in, once React has committed.
 */
export function afterPaint(fn: () => void, clock: PaintClock = pageClock): () => void {
  if (clock.hidden()) {
    const id = clock.later(fn)
    return () => clock.cancelLater(id)
  }
  const id = clock.frame(fn)
  return () => clock.cancelFrame(id)
}
