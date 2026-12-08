import { useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore, type MouseEvent } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { useParams, useSearchParams } from 'react-router-dom'
import { CheckCircle2, ChevronLeft, ChevronRight, List, Sun, SunDim, X } from 'lucide-react'
import { toast } from 'sonner'

import { AskStep } from '@/components/kitchen/ask-step'
import { StepVideoLink } from '@/components/kitchen/step-video-link'
import { useDirection } from '@/i18n'
import { usePageTitle } from '@/hooks/use-page-title'
import { useVoiceCook } from '@/hooks/use-voice-cook'
import { kitchen } from '@/lib/kitchen'
import { recipeDirection } from '@/lib/kitchen-format'
import { isNativeApp } from '@/lib/native/app-mode'
import { goBackCloser, isPath, isPlainClick } from '@/lib/native/navigation'
import { isPageShortcut } from '@/lib/page-keys'
import { isPageVisible, platform, subscribePageVisibility } from '@/lib/platform'
import { AppLink } from '@/components/app-link'
import { useOfflineSession } from '@/hooks/use-offline-scope'
import { Button } from '@/components/ui/button'
import { Progress } from '@/components/ui/progress'
import { Sheet, SheetClose, SheetContent, SheetHeader, SheetTitle } from '@/components/ui/sheet'
import { errorText } from '@/components/kitchen/bits'
import { IngredientList } from '@/components/kitchen/recipe-parts'
import { TimerChip, TimerTray } from '@/components/kitchen/timers'
import { VoiceNote, VoicePanel, VoiceToggle } from '@/components/kitchen/voice-cook'
import { useUnitPreference } from '@/hooks/use-unit-preference'

/**
 * Keep the screen on while cooking: released while hidden, re-acquired when the screen comes back.
 * `unavailable` while nothing can keep it on: no wake lock here (a browser on plain HTTP) or a refused lease.
 */
function useWakeLock(): { supported: boolean; active: boolean; unavailable: boolean; toggle: () => void } {
  const [supported] = useState(platform.wakeLock.isSupported)
  const [wanted, setWanted] = useState(supported)
  const [active, setActive] = useState(false)
  const [failed, setFailed] = useState(false)

  useEffect(() => {
    if (!supported || !wanted) return
    let release: (() => Promise<void>) | null = null
    // Bumped by every acquire and drop, so an acquire that resolves late releases its own lease.
    let attempt = 0
    const drop = () => {
      attempt += 1
      const held = release
      release = null
      setActive(false)
      if (held) void held()
    }
    const acquire = async () => {
      if (release || !isPageVisible()) return
      const mine = ++attempt
      try {
        const held = await platform.wakeLock.acquire(() => {
          if (release === held) drop()
        })
        if (mine !== attempt || !isPageVisible()) return void held()
        release = held
        setActive(true)
        setFailed(false)
      } catch {
        if (mine !== attempt) return
        setActive(false)
        setFailed(true)
      }
    }
    const onVisibility = () => (isPageVisible() ? void acquire() : drop())
    void acquire()
    const offVisibility = subscribePageVisibility(onVisibility)
    return () => {
      offVisibility()
      drop()
    }
  }, [supported, wanted])

  return { supported, active, unavailable: !supported || (wanted && failed), toggle: () => setWanted((w) => !w) }
}

const TEXT_INPUTS = new Set(['text', 'search', 'email', 'url', 'tel', 'number', 'password'])

function isTextEntry(target: EventTarget | null): boolean {
  if (target instanceof HTMLInputElement) return TEXT_INPUTS.has(target.type)
  return target instanceof HTMLTextAreaElement || (target instanceof HTMLElement && target.isContentEditable)
}

// The script twin of the cook-wide variant in index.css: ingredients beside the step, no sheet.
const COOK_WIDE_QUERY = '(min-width: 52.5rem) and (min-height: 35rem)'

/** Follows the window live, so unfolding a foldable or resizing a window switches layouts without a reload. */
function useCookWide(): boolean {
  return useSyncExternalStore(
    (onChange) => {
      const media = window.matchMedia?.(COOK_WIDE_QUERY)
      media?.addEventListener('change', onChange)
      return () => media?.removeEventListener('change', onChange)
    },
    () => window.matchMedia?.(COOK_WIDE_QUERY).matches ?? false,
  )
}

// One key per hint: dismissing the plain-HTTP hint must not hide the refused-lease one, or the reverse.
const WAKE_HINT_KEYS = { http: 'cook-wake-hint-dismissed:http', refused: 'cook-wake-hint-dismissed:refused' } as const

/** Says why the screen may sleep and what to do instead; each kind is dismissed once per device. */
function WakeLockHint() {
  const { t } = useTranslation()
  const insecure = !isNativeApp() && typeof window !== 'undefined' && window.isSecureContext === false
  const key = WAKE_HINT_KEYS[insecure ? 'http' : 'refused']
  const [dismissed, setDismissed] = useState(() => {
    try {
      return localStorage.getItem(key) === '1'
    } catch {
      return false
    }
  })
  if (dismissed) return null
  const dismiss = () => {
    try {
      localStorage.setItem(key, '1')
    } catch {
      // Private mode: hide it for this visit only.
    }
    setDismissed(true)
  }
  return (
    <div role="status" className="flex items-center gap-2 border-b bg-muted/50 px-4 py-2 text-sm text-muted-foreground">
      <SunDim className="size-4 shrink-0" />
      <p className="flex-1">{insecure ? t('cook.wakeHintHttp') : t('cook.wakeHint')}</p>
      <Button variant="ghost" size="icon-sm" onClick={dismiss} aria-label={t('cook.dismissHint')}><X /></Button>
    </div>
  )
}

export function CookModePage() {
  const { recipeId = '' } = useParams()
  const [params] = useSearchParams()
  const { t } = useTranslation()
  usePageTitle()
  useOfflineSession()
  const dir = useDirection()
  const [units] = useUnitPreference()
  const servings = Number(params.get('servings')) || null
  const [index, setIndex] = useState(0)
  const [showAll, setShowAll] = useState(false)
  const [checked, setChecked] = useState<Set<number>>(new Set())
  const wake = useWakeLock()
  const touch = useRef<number | null>(null)
  const panel = useRef<HTMLElement>(null)
  const wide = useCookWide()
  // The panel beside the step shows the same list, so a sheet left open while the window widens closes.
  if (wide && showAll) setShowAll(false)

  const { data: recipe, error } = useQuery({
    queryKey: ['kitchen', 'recipe', recipeId, servings, units],
    queryFn: () => kitchen.getRecipeOrGone(recipeId, { servings, units }),
  })
  const total = recipe?.steps.length ?? 0
  const finished = index >= total

  const moveTo = useCallback((next: number) => {
    const clamped = Math.max(0, Math.min(total, next))
    if (clamped === index) return
    setIndex(clamped)
    void platform.haptic.play('selection')
  }, [index, total])
  const go = useCallback((delta: number) => moveTo(index + delta), [index, moveTo])
  const voice = useVoiceCook({ recipe: recipe ?? null, index, finished, go })
  // Back to the recipe below, never a new copy of it on top: Back would then return to this finished screen.
  // Once per recipe: a second exit before this screen goes away would leave the recipe too.
  const exit = useMemo(() => {
    const recipePath = `/library/${recipeId}`
    return goBackCloser(recipePath, { accept: isPath(recipePath) })
  }, [recipeId])
  // The exit links keep their href for a new tab; a plain click goes back instead of following it.
  const exitOnClick = (e: MouseEvent) => {
    if (!isPlainClick(e)) return
    e.preventDefault()
    exit()
  }

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (!isPageShortcut(e)) return
      // Typing a question: arrows and Space edit the text instead of turning the page.
      if (isTextEntry(e.target)) return
      // Space toggles a focused ingredient's checkbox in the panel instead of turning the page.
      if (e.key === ' ' && e.target instanceof Element && e.target.closest('[data-cook-ingredients]')) return
      const forward = dir === 'rtl' ? 'ArrowLeft' : 'ArrowRight'
      const back = dir === 'rtl' ? 'ArrowRight' : 'ArrowLeft'
      if (e.key === forward || e.key === ' ' || e.key === 'PageDown') { e.preventDefault(); go(1) }
      else if (e.key === back || e.key === 'PageUp') { e.preventDefault(); go(-1) }
      else if (e.key === 'Escape' && !e.repeat) exit()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [dir, go, exit])

  // Bring the step's first ingredient into view in the panel beside it. Instant, so reduced motion holds too.
  useEffect(() => {
    if (wide) panel.current?.querySelector('[data-highlight]')?.scrollIntoView({ block: 'nearest' })
  }, [wide, index, recipe])

  // Full screen like the steps below, so clear of the notch and the system bars too.
  if (error && !recipe) return <div className="safe-insets"><p className="p-6 text-destructive">{errorText(error)}</p></div>
  if (recipe === null) return <div className="safe-insets"><p className="p-6 text-muted-foreground">{t('recipe.notFound')}</p></div>
  if (!recipe) return <div className="safe-insets flex h-svh items-center justify-center text-muted-foreground">{t('common.loading')}</div>

  const contentDir = recipeDirection(recipe)
  const step = recipe.steps[index]
  const used = step ? recipe.ingredients.filter((i) => step.ingredient_refs.includes(i.position)) : []
  const Prev = dir === 'rtl' ? ChevronRight : ChevronLeft
  const Next = dir === 'rtl' ? ChevronLeft : ChevronRight
  const toggle = (p: number) => setChecked((s) => { const n = new Set(s); if (n.has(p)) n.delete(p); else n.add(p); return n })

  const markCooked = async () => {
    try {
      await kitchen.markCooked(recipe.id, { servings })
      toast.success(t('cooked.done'))
      exit()
    } catch (err) {
      toast.error(errorText(err))
    }
  }

  return (
    <div
      className="safe-insets flex h-svh flex-col bg-background"
      onTouchStart={(e) => { touch.current = e.touches[0].clientX }}
      onTouchEnd={(e) => {
        if (touch.current === null) return
        const dx = e.changedTouches[0].clientX - touch.current
        touch.current = null
        if (Math.abs(dx) < 60) return
        const forward = dir === 'rtl' ? dx > 0 : dx < 0
        go(forward ? 1 : -1)
      }}
    >
      <header className="flex items-center gap-2 border-b px-4 py-2">
        <Button variant="ghost" size="icon" asChild aria-label={t('cook.exit')}>
          <AppLink to={`/library/${recipe.id}`} onClick={exitOnClick}><X /></AppLink>
        </Button>
        <div className="min-w-0 flex-1">
          {/* The screen's h1, so route focus has a target; looks like the line under it. */}
          <h1 className="truncate text-base font-medium"><bdi>{recipe.name}</bdi></h1>
          <p className="text-xs text-muted-foreground">
            {finished ? t('cook.finished') : t('cook.stepOf', { n: index + 1, total })} · {t('recipe.servingsLabel', { count: recipe.servings ?? 0 })}
          </p>
        </div>
        <VoiceToggle voice={voice} />
        {wake.supported && (
          <Button variant="ghost" size="icon" onClick={wake.toggle} role="switch" aria-checked={wake.active} aria-label={t('cook.keepAwake')} title={isNativeApp() ? undefined : t(wake.active ? 'cook.awakeOn' : 'cook.awakeOff')}>
            {wake.active ? <Sun /> : <SunDim className="opacity-50" />}
          </Button>
        )}
        <Button variant="outline" size="sm" className="cook-wide:hidden" onClick={() => setShowAll(true)}><List className="size-4" />{t('recipe.ingredients')}</Button>
      </header>
      <Progress value={total ? (Math.min(index, total) / total) * 100 : 0} className="h-1 rounded-none" aria-label={t('cook.progress')} />
      {wake.unavailable && <WakeLockHint />}
      <VoiceNote voice={voice} />

      {/* Wide and tall enough: the whole list beside the step, at the start side (the right in Hebrew). */}
      <div className="flex min-h-0 flex-1 flex-col cook-wide:flex-row">
        {step && (
          <aside
            ref={panel}
            data-cook-ingredients
            aria-label={t('recipe.ingredients')}
            className="hidden w-80 shrink-0 overflow-y-auto border-e px-4 py-6 cook-wide:block xl:w-96"
          >
            <p className="mb-2 text-xs font-semibold tracking-wide text-muted-foreground uppercase">{t('recipe.ingredients')}</p>
            <IngredientList ingredients={recipe.ingredients} dir={contentDir} checked={checked} highlight={step.ingredient_refs} onToggle={toggle} />
          </aside>
        )}
        {/* my-auto, not justify-center: a step taller than the screen (the keyboard is up) still scrolls to its top. */}
        <main className="flex min-w-0 flex-1 flex-col items-center overflow-y-auto px-6 py-8">
          {finished ? (
            <div className="my-auto flex flex-col items-center gap-4 text-center">
              <CheckCircle2 className="size-14 text-primary" />
              <p className="text-2xl font-semibold">{t('cook.enjoy')}</p>
              <div className="flex gap-2">
                <Button onClick={() => void markCooked()}>{t('recipe.cooked')}</Button>
                <Button variant="outline" asChild><AppLink to={`/library/${recipe.id}`} onClick={exitOnClick}>{t('cook.back')}</AppLink></Button>
              </div>
            </div>
          ) : step ? (
            <div className="my-auto grid w-full max-w-3xl gap-6">
              {step.section && <p className="text-sm font-semibold tracking-wide text-muted-foreground uppercase" dir={contentDir ?? 'auto'}>{step.section}</p>}
              <p className="selectable text-2xl leading-relaxed md:text-3xl" dir={contentDir ?? 'auto'}>{step.text}</p>
              {step.timers.length > 0 && (
                <div className="flex flex-wrap gap-2">
                  {step.timers.map((timer, i) => <TimerChip key={i} timer={timer} recipe={recipe.name} className="px-3 py-1.5 text-base" />)}
                </div>
              )}
              <StepVideoLink sourceUrl={recipe.source_url} startS={step.start_s} className="text-base" />
              <AskStep key={index} recipeId={recipe.id} step={index} servings={servings} units={units} />
              {used.length > 0 && (
                <div className="rounded-xl border bg-muted/30 p-4 cook-wide:hidden">
                  <p className="mb-2 text-xs font-semibold tracking-wide text-muted-foreground uppercase">{t('cook.forThisStep')}</p>
                  <IngredientList ingredients={used} dir={contentDir} />
                </div>
              )}
            </div>
          ) : (
            <p className="my-auto text-muted-foreground">{t('recipe.noSteps')}</p>
          )}
        </main>
      </div>

      <VoicePanel voice={voice} />
      {/* In the flow above the step nav: a fixed tray covered "Previous" on a phone. */}
      <TimerTray inline />
      <footer className="flex items-center justify-between gap-3 border-t px-4 py-3">
        <Button variant="outline" size="lg" onClick={() => go(-1)} disabled={index === 0}>
          <Prev className="size-5" />{t('cook.previous')}
        </Button>
        <div className="hidden gap-1 sm:flex">
          {recipe.steps.map((s, i) => (
            <button key={s.position} type="button" aria-label={t('cook.stepOf', { n: i + 1, total })} onClick={() => moveTo(i)}
              className={`size-2 rounded-full ${i === index ? 'bg-primary' : i < index ? 'bg-primary/40' : 'bg-muted-foreground/30'}`} />
          ))}
        </div>
        <Button size="lg" onClick={() => go(1)} disabled={finished}>
          {index === total - 1 ? t('cook.finish') : t('cook.next')}<Next className="size-5" />
        </Button>
      </footer>

      <Sheet open={showAll} onOpenChange={setShowAll}>
        {/* The close button sits in the padded header: an absolute one would ignore the insets. */}
        <SheetContent side={dir === 'rtl' ? 'left' : 'right'} showCloseButton={false} className="safe-insets overflow-y-auto">
          <SheetHeader className="flex-row items-center justify-between">
            <SheetTitle>{t('recipe.ingredients')}</SheetTitle>
            <SheetClose asChild>
              <Button variant="ghost" size="icon-sm" aria-label={t('common.close')}><X /></Button>
            </SheetClose>
          </SheetHeader>
          <div className="px-4 pb-6">
            <IngredientList
              ingredients={recipe.ingredients}
              dir={contentDir}
              checked={checked}
              highlight={step?.ingredient_refs}
              onToggle={toggle}
            />
          </div>
        </SheetContent>
      </Sheet>
    </div>
  )
}
