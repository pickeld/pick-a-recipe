// P1-0 navigator spike only; never merged. Everything here renders nothing
// unless the bundle was built with VITE_PAR_SPIKE=1. Contract: mobile/spike/README.md.
import { useEffect, useLayoutEffect, useSyncExternalStore } from 'react'
import { useLocation, useNavigate, useNavigationType } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'

import { AppLink } from '@/components/app-link'
import { spikeLifecycle, type SpikeLifecycle } from '@/lib/native/spike-lifecycle'

export const SPIKE = import.meta.env.VITE_PAR_SPIKE === '1'

export type SpikeRouteId = 'extract' | 'library' | 'recipe' | 'cook' | 'planner' | 'shopping' | 'login'

type Fixture = { recipeIds: string[] }

// Spike-only text, never shipped, so it lives here rather than in the locales.
const TEXT = {
  en: { title: 'Spike fixture', recipe: 'Open recipe', recipe2: 'Open second recipe', cook: 'Cook mode', missing: 'Missing recipe', open: 'Open overlay', overlay: 'Overlay', close: 'Close' },
  he: { title: 'מתקן ניסוי', recipe: 'פתח מתכון', recipe2: 'פתח מתכון שני', cook: 'מצב בישול', missing: 'מתכון חסר', open: 'פתח שכבה', overlay: 'שכבה', close: 'סגור' },
}

function useText() {
  const { i18n } = useTranslation()
  return i18n.language.startsWith('he') ? TEXT.he : TEXT.en
}

async function fetchFixture(): Promise<Fixture> {
  const response = await fetch('/__spike/fixture', { credentials: 'same-origin' })
  if (!response.ok) throw new Error(`fixture ${response.status}`)
  return (await response.json()) as Fixture
}

function statusOf(error: unknown): number {
  const status = (error as { status?: unknown } | null)?.status
  return typeof status === 'number' ? status : 0
}

function useOverlayOpen(lifecycle: SpikeLifecycle | null): boolean {
  return useSyncExternalStore(
    (listener) => lifecycle?.subscribeOverlay(listener) ?? (() => {}),
    () => lifecycle?.overlay ?? false,
  )
}

/** Router callbacks and the overlay. Mounted once inside BrowserRouter; main's seam handles refresh and back. */
function Root() {
  const navigate = useNavigate()
  const location = useLocation()
  const navigationType = useNavigationType()
  const lifecycle = spikeLifecycle()

  useLayoutEffect(() => {
    lifecycle?.attachRouter({
      navigate: (path, replace) => void navigate(path, { replace }),
      go: (delta) => void navigate(delta),
    })
  }, [lifecycle, navigate])

  useLayoutEffect(() => {
    const state: unknown = window.history.state
    const idx = typeof state === 'object' && state !== null ? (state as { idx?: unknown }).idx : undefined
    lifecycle?.routeChanged(
      { key: location.key, idx: typeof idx === 'number' ? idx : 0, path: location.pathname + location.search + location.hash },
      navigationType,
    )
  }, [lifecycle, location, navigationType])

  return <Overlay lifecycle={lifecycle} />
}

function Overlay({ lifecycle }: { lifecycle: SpikeLifecycle | null }) {
  const open = useOverlayOpen(lifecycle)
  const text = useText()
  if (!open || !lifecycle) return null
  return (
    <div role="dialog" aria-label="par.overlay" className="fixed inset-0 z-50 flex items-center justify-center bg-black/50">
      <div className="rounded-xl bg-background p-6 shadow-lg">
        <p className="mb-4 font-semibold">{text.overlay}</p>
        <button type="button" aria-label="par.overlay.close" className="rounded-md border px-3 py-1.5" onClick={() => lifecycle.setOverlay(false)}>
          {text.close}
        </button>
      </div>
    </div>
  )
}

type FixtureProps = { route: SpikeRouteId; error?: unknown; recipeId?: string }

/**
 * Render it only where the route's real content renders: it reports the route
 * ready (or failed, given `error`) for this history entry, and carries the
 * test links, the overlay control and the ready marker.
 */
function RouteFixture({ route, error, recipeId }: FixtureProps) {
  const { key } = useLocation()
  const lifecycle = spikeLifecycle()
  const text = useText()
  const fixture = useQuery({ queryKey: ['par-spike-fixture'], queryFn: fetchFixture, staleTime: Infinity, retry: false })
  const settled = fixture.isSuccess || fixture.isError
  const failed = error !== undefined && error !== null
  const status = failed ? statusOf(error) : null

  useEffect(() => {
    if (!lifecycle || !settled) return
    if (status === null) lifecycle.routeReady(key)
    else lifecycle.routeFailed(key, status, `route ${route} failed`)
  }, [lifecycle, key, settled, status, route])

  if (!settled) return null
  const ids = fixture.data?.recipeIds ?? []
  const first = ids[0]
  const other = ids.find((id) => id !== recipeId)
  const link = 'rounded-md border bg-background px-2 py-1 text-xs'
  const marker = status === null ? `par.ready.${route}` : `par.failed.${route}`
  // Fixed, so the test links stay on screen however far the page is scrolled.
  return (
    <section
      data-par-route={route}
      data-par-key={key}
      className="no-print fixed inset-x-2 bottom-[calc(env(safe-area-inset-bottom)+0.5rem)] z-40 flex flex-wrap items-center gap-2 rounded-lg border border-dashed bg-background/90 p-2 text-xs"
    >
      <span className="sr-only" data-par-id={marker}>{marker}</span>
      <span className="text-muted-foreground">{text.title}</span>
      {route !== 'recipe' && route !== 'cook' && route !== 'login' && first && (
        <AppLink to={`/library/${first}`} aria-label="par.link.recipe" className={link}>{text.recipe}</AppLink>
      )}
      {route === 'recipe' && recipeId && (
        <>
          {other && <AppLink to={`/library/${other}`} aria-label="par.link.recipe2" className={link}>{text.recipe2}</AppLink>}
          <AppLink to={`/library/${recipeId}/cook`} aria-label="par.link.cook" className={link}>{text.cook}</AppLink>
          <AppLink to="/library/999999999" aria-label="par.link.missing" className={link}>{text.missing}</AppLink>
        </>
      )}
      {route !== 'login' && (
        <button type="button" aria-label="par.overlay.open" className={link} onClick={() => lifecycle?.setOverlay(true)}>
          {text.open}
        </button>
      )}
    </section>
  )
}

export const SpikeRoot = SPIKE ? Root : () => null
export const SpikeFixture = SPIKE ? RouteFixture : (_props: FixtureProps) => null
