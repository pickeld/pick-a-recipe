import { useEffect, useRef, useState, type ReactNode } from 'react'
import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
// oxlint-disable-next-line no-restricted-imports -- browser-only: Edit opens its dialog over the page with state, after proposeVisit declines
import { useLocation, useNavigate, useParams } from 'react-router-dom'
import {
  ArrowLeft, CalendarPlus, CheckCircle2, ChefHat, Clock, Copy, Download, ExternalLinkIcon, FileText, Flame, FolderPlus, Heart, ImagePlus,
  Languages, Link2, Link2Off, ListPlus, Loader2, MoreHorizontal, Pencil, Printer, Sparkles, Star, Tags, Timer, Trash2, Users, Wand2,
} from 'lucide-react'
import { toast } from 'sonner'

import { isUnavailable, kitchen, type Ingredient, type Recipe } from '@/lib/kitchen'
import { RECIPE_EXPORTS, type RecipeExportFormat } from '@/lib/recipe-exports'
import { isoToMinutes, recipeDirection } from '@/lib/kitchen-format'
import type { KosherUserValue } from '@/lib/kosher'
import { TRANSLATION_LANGUAGES, applyTranslation, type TranslationLanguage } from '@/lib/translation'
import { documentTitle, claimDocumentTitle } from '@/lib/document-title'
import { over } from '@/lib/modal-route'
import { appGoBack, appNavigate, isOutside, proposeVisit } from '@/lib/native/navigation'
import { isNativeApp } from '@/lib/native/app-mode'
import { PlatformError, absoluteUrl, platform } from '@/lib/platform'
import { cn } from '@/lib/utils'
import { AppLink } from '@/components/app-link'
import { ExternalLink } from '@/components/external-link'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { useNativeConfirm } from '@/components/ui/native-confirm'
import { NativeMenu } from '@/components/ui/native-menu'
import { Skeleton } from '@/components/ui/skeleton'
import { Textarea } from '@/components/ui/textarea'
import { Rating, RecipeImage, errorText, useMinutesLabel } from '@/components/kitchen/bits'
import { useUnitPreference } from '@/hooks/use-unit-preference'
import { useWakeLock } from '@/hooks/use-wake-lock'
import { KosherPanel } from '@/components/kitchen/kosher'
import { TagPills } from '@/components/kitchen/tag-pills'
import { BasedOnCredit, CreatorCredit, IngredientList, NutritionPanel, ServingsStepper, StepList, UnitToggle } from '@/components/kitchen/recipe-parts'

function SubstituteDialog({ ingredient, recipeId, onClose }: { ingredient: Ingredient | null; recipeId: string; onClose: () => void }) {
  const { t } = useTranslation()
  const { data, isLoading, error } = useQuery({
    queryKey: ['kitchen', 'substitute', recipeId, ingredient?.food],
    queryFn: () => kitchen.substitute(ingredient!.food || ingredient!.raw, recipeId),
    enabled: !!ingredient,
    retry: false,
    staleTime: Infinity,
  })
  return (
    <Dialog open={!!ingredient} onOpenChange={(v) => !v && onClose()}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{t('substitute.title', { food: ingredient?.food || ingredient?.raw })}</DialogTitle>
          <DialogDescription>{t('substitute.description')}</DialogDescription>
        </DialogHeader>
        {isLoading && <div className="flex items-center gap-2 text-sm text-muted-foreground"><Loader2 className="size-4 animate-spin" />{t('souschef.thinking')}</div>}
        {error && <p className="text-sm text-destructive">{isUnavailable(error) ? t('souschef.unavailable') : errorText(error)}</p>}
        <ul className="grid gap-3">
          {data?.options.map((o, i) => (
            <li key={i} className="rounded-lg border p-3" dir="auto">
              <p className="font-medium">{o.use} <span className="text-sm font-normal text-muted-foreground">· {o.amount}</span></p>
              {o.notes && <p className="text-sm text-muted-foreground">{o.notes}</p>}
            </li>
          ))}
        </ul>
      </DialogContent>
    </Dialog>
  )
}

function ReviewDialog({ recipeId, open, onClose }: { recipeId: string; open: boolean; onClose: () => void }) {
  const { t } = useTranslation()
  const { data, isLoading, error } = useQuery({
    queryKey: ['kitchen', 'review', recipeId],
    queryFn: () => kitchen.review(recipeId),
    enabled: open,
    retry: false,
  })
  return (
    <Dialog open={open} onOpenChange={(v) => !v && onClose()}>
      <DialogContent className="sm:max-w-lg">
        <DialogHeader><DialogTitle>{t('review.title')}</DialogTitle></DialogHeader>
        {isLoading && <div className="flex items-center gap-2 text-sm text-muted-foreground"><Loader2 className="size-4 animate-spin" />{t('souschef.thinking')}</div>}
        {error && <p className="text-sm text-destructive">{isUnavailable(error) ? t('souschef.unavailable') : errorText(error)}</p>}
        {data && (
          <div className="grid gap-3" dir="auto">
            <p>{data.summary}</p>
            {data.issues.map((issue, i) => (
              <div key={i} className="rounded-lg border p-3">
                <Badge variant="outline" className="mb-1">{t(`review.kinds.${issue.kind}`)}</Badge>
                <p className="text-sm">{issue.detail}</p>
                <p className="text-sm text-muted-foreground">→ {issue.suggestion}</p>
              </div>
            ))}
          </div>
        )}
      </DialogContent>
    </Dialog>
  )
}

function CookedDialog({ recipe, servings, open, onClose }: { recipe: Recipe; servings: number | null; open: boolean; onClose: () => void }) {
  const { t } = useTranslation()
  const qc = useQueryClient()
  const [note, setNote] = useState('')
  const mark = useMutation({
    mutationFn: () => kitchen.markCooked(recipe.id, { servings, note }),
    onSuccess: () => {
      toast.success(t('cooked.done'))
      void qc.invalidateQueries({ queryKey: ['kitchen', 'recipe', recipe.id] })
      void qc.invalidateQueries({ queryKey: ['kitchen', 'recipes'] })
      onClose()
    },
    onError: (e) => toast.error(errorText(e)),
  })
  return (
    <Dialog open={open} onOpenChange={(v) => !v && onClose()}>
      <DialogContent>
        <DialogHeader><DialogTitle>{t('cooked.title')}</DialogTitle></DialogHeader>
        <Textarea placeholder={t('cooked.note')} value={note} onChange={(e) => setNote(e.target.value)} rows={2} />
        <DialogFooter>
          <Button variant="outline" onClick={onClose}>{t('common.cancel')}</Button>
          <Button onClick={() => mark.mutate()} disabled={mark.isPending}>{t('cooked.save')}</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

const TILE_TONES = {
  sky: 'bg-sky-100 text-sky-700 dark:bg-sky-950 dark:text-sky-300',
  violet: 'bg-violet-100 text-violet-700 dark:bg-violet-950 dark:text-violet-300',
  emerald: 'bg-emerald-100 text-emerald-700 dark:bg-emerald-950 dark:text-emerald-300',
  orange: 'bg-orange-100 text-orange-700 dark:bg-orange-950 dark:text-orange-300',
} as const

function StatTile({ icon, label, value, tone }: { icon: ReactNode; label: string; value: string; tone: keyof typeof TILE_TONES }) {
  return (
    <div data-stat-tile className="flex items-center gap-2.5 rounded-xl border bg-card p-2.5">
      <span className={cn('grid size-9 shrink-0 place-items-center rounded-lg [&_svg]:size-4.5', TILE_TONES[tone])}>{icon}</span>
      <div className="min-w-0">
        <p className="text-xs leading-tight break-words text-muted-foreground">{label}</p>
        <p className="leading-snug font-semibold break-words tabular-nums">{value}</p>
      </div>
    </div>
  )
}

export function RecipePage() {
  const NameHeading = isNativeApp() ? 'h1' : 'h2'
  const SectionHeading = isNativeApp() ? 'h2' : 'h3'
  const { recipeId = '' } = useParams()
  const location = useLocation()
  const navigate = useNavigate()
  const { t } = useTranslation()
  const qc = useQueryClient()
  const minutesLabel = useMinutesLabel()
  const [units, setUnits] = useUnitPreference()
  // A recipe is read from the counter: the screen stays on while this page shows, like cook mode.
  useWakeLock()
  const [servings, setServings] = useState<number | null>(null)
  const [checked, setChecked] = useState<Set<number>>(new Set())
  const [imageIndex, setImageIndex] = useState(0)
  const [cookedOpen, setCookedOpen] = useState(false)
  const [reviewOpen, setReviewOpen] = useState(false)
  const [confirm, confirmDialog] = useNativeConfirm()
  const [substitute, setSubstitute] = useState<Ingredient | null>(null)
  const [aiBusy, setAiBusy] = useState<string | null>(null)
  const [shownLang, setShownLang] = useState<TranslationLanguage | null>(null)
  const fileRef = useRef<HTMLInputElement>(null)

  useEffect(() => {
    setServings(null)
    setChecked(new Set())
    setImageIndex(0)
    setShownLang(null)
  }, [recipeId])

  const key = ['kitchen', 'recipe', recipeId, servings, units] as const
  const { data: recipe, isLoading, error, isPlaceholderData } = useQuery({
    queryKey: key,
    queryFn: () => kitchen.getRecipeOrGone(recipeId, { servings, units }),
    placeholderData: keepPreviousData,
  })
  const { data: collections } = useQuery({ queryKey: ['kitchen', 'collections'], queryFn: kitchen.collections })
  const manualCollections = collections?.collections.filter((c) => !c.smart) ?? []
  // The route may name the recipe by slug; translations are stored by id. Keyed by the units of the
  // recipe on screen, which lag `units` while the new one loads, so words and amounts match.
  const recipeKey = recipe?.id ?? ''
  const shownUnits = recipe?.units ?? 'original'
  const shownServings = recipe?.servings ?? null
  const { data: translation } = useQuery({
    queryKey: ['kitchen', 'translation', recipeKey, shownLang, shownUnits, shownServings],
    queryFn: () => kitchen.getTranslation(recipeKey, shownLang as TranslationLanguage, shownUnits, shownServings),
    enabled: !!shownLang && !!recipeKey,
    // Switching units keeps the words on screen until their converted copy arrives.
    placeholderData: (previous, query) =>
      query?.queryKey[2] === recipeKey && query.queryKey[3] === shownLang ? previous : undefined,
  })
  const [note, setNote] = useState<string | null>(null)

  useEffect(() => {
    // Named after its recipe, over the route's own "Library".
    return claimDocumentTitle(documentTitle(recipe?.name || t('nav.library'), isNativeApp()))
  }, [recipe?.name, t])

  const invalidate = () => {
    void qc.invalidateQueries({ queryKey: ['kitchen', 'recipe', recipeId] })
    void qc.invalidateQueries({ queryKey: ['kitchen', 'recipes'] })
  }

  const meta = useMutation({
    mutationFn: (m: Parameters<typeof kitchen.setMeta>[1]) => kitchen.setMeta(recipeId, m),
    onSuccess: invalidate,
    onError: (e) => toast.error(errorText(e)),
  })

  const setTags = useMutation({
    mutationFn: (tags: string[]) => kitchen.updateRecipe(recipeId, { tags }),
    onSuccess: () => {
      invalidate()
      void qc.invalidateQueries({ queryKey: ['kitchen', 'tags'] })
    },
    onError: (e) => toast.error(errorText(e)),
  })

  const setKosher = useMutation({
    mutationFn: (value: KosherUserValue | null) => kitchen.setKosher(recipeId, value),
    onSuccess: invalidate,
    onError: (e) => toast.error(errorText(e)),
  })

  const target = servings ?? recipe?.base_servings ?? 1

  if (isLoading) {
    return (
      <div className="mx-auto grid max-w-5xl gap-4">
        <Skeleton className="h-64 rounded-xl" />
        <Skeleton className="h-8 w-1/2" />
        <Skeleton className="h-40" />
      </div>
    )
  }
  // A failed refetch keeps the saved recipe on screen, as when the server is unreachable.
  const showError = error && (!recipe || isPlaceholderData)
  if (showError || !recipe) {
    return <p className="text-destructive">{showError ? errorText(error) : t('recipe.notFound')}</p>
  }

  // A translation changes only the words on screen; actions keep using `recipe`.
  const active = shownLang && translation?.lang === shownLang ? translation : null
  const shown = active ? applyTranslation(recipe, active) : recipe
  const contentDir = active ? active.dir : recipeDirection(recipe)
  const translations = recipe.translations ?? []
  const missing = recipe.ingredients.filter((i) => !checked.has(i.position))
  const image = recipe.images[imageIndex]?.url ?? recipe.image_url

  const addToShopping = async (onlyMissing: boolean) => {
    try {
      const res = await kitchen.generateShopping({
        recipe_id: recipe.id, servings: target,
        only_foods: onlyMissing ? missing.map((i) => i.food).filter(Boolean) : undefined,
      })
      void qc.invalidateQueries({ queryKey: ['kitchen', 'shopping'] })
      toast.success(t('shopping.addedFromRecipe', { count: res.added }), {
        action: { label: t('nav.shopping'), onClick: () => appNavigate('/shopping') },
      })
    } catch (err) {
      toast.error(errorText(err))
    }
  }

  const runAi = async (name: string, fn: () => Promise<unknown>) => {
    setAiBusy(name)
    try {
      await fn()
    } catch (err) {
      toast.error(isUnavailable(err) ? t('souschef.unavailable') : errorText(err))
    } finally {
      setAiBusy(null)
    }
  }

  const translateTo = (lang: TranslationLanguage) => runAi('translate', async () => {
    await kitchen.translate(recipe.id, lang)
    // The POST answers in the original units. Hidden copies of the old translation go, so a re-opened one is
    // fetched fresh; the copy on screen is refetched.
    qc.removeQueries({ queryKey: ['kitchen', 'translation', recipe.id, lang], type: 'inactive' })
    await qc.invalidateQueries({ queryKey: ['kitchen', 'translation', recipe.id, lang] })
    setShownLang(lang)
    invalidate()
    toast.success(t('translate.done', { language: t(`translate.languages.${lang}`) }))
  })

  const copied = (url: string) => toast.success(t('share.copied'), { description: url, duration: 10000 })
  const failed = (key: 'share.failed' | 'share.copyFailed', url: string) =>
    toast.error(t(key), { description: url, duration: 30000, action: { label: t('common.copy'), onClick: () => void copyLink(url) } })
  const copyLink = (url: string) => platform.clipboard.write(url).then(() => copied(url), () => failed('share.copyFailed', url))

  const share = async () => {
    let url: string
    try {
      url = absoluteUrl((await kitchen.share(recipe.id)).url)
    } catch (err) {
      toast.error(errorText(err))
      return
    }
    invalidate()
    try {
      if ((await platform.share({ url, title: recipe.name })) === 'copied') copied(url)
    } catch (err) {
      failed(err instanceof PlatformError && err.code === 'shareFailed' ? 'share.failed' : 'share.copyFailed', url)
    }
  }

  const editPath = `/library/${recipe.id}/edit`
  const exportAs = (format: RecipeExportFormat) =>
    platform.download({ url: kitchen.exportUrl(recipe.id, format) }).catch(() => toast.error(t('platform.downloadFailed')))
  const confirmDelete = async () => {
    const confirmed = await confirm({
      title: t('recipe.deleteTitle'),
      message: t('recipe.deleteBody', { name: recipe.name }),
      confirmLabel: t('common.delete'),
      destructive: true,
    })
    if (!confirmed) return
    try {
      await kitchen.deleteRecipe(recipe.id)
    } catch {
      toast.error(t('recipe.deleteFailed'))
      return
    }
    void qc.invalidateQueries({ queryKey: ['kitchen', 'recipes'] })
    // Back to the screen below, unless it shows this recipe too (its cook mode or editor): never a deleted page.
    appGoBack('/library', { accept: isOutside(`/library/${recipe.id}`) })
  }

  return (
    <div className="recipe-print @container mx-auto max-w-5xl">
      <div className="no-print mb-3 flex items-center justify-between gap-2">
        <Button variant="ghost" size="sm" asChild>
          <AppLink to="/library"><ArrowLeft className="size-4 rtl:rotate-180" />{t('nav.library')}</AppLink>
        </Button>
        <div className="flex flex-wrap items-center gap-1.5">
          <Button size="sm" asChild>
            <AppLink to={`/library/${recipe.id}/cook?servings=${target}`}><ChefHat className="size-4" />{t('recipe.cook')}</AppLink>
          </Button>
          <Button size="sm" variant="outline" asChild>
            <AppLink to={`/library/${recipe.id}/plan?servings=${target}`} state={over(location)}><CalendarPlus className="size-4" />{t('recipe.plan')}</AppLink>
          </Button>
          <Button size="sm" variant="outline" onClick={() => setCookedOpen(true)}><CheckCircle2 className="size-4" />{t('recipe.cooked')}</Button>
          <NativeMenu
            align="end"
            className="w-56"
            items={[
              {
                label: t('common.edit'),
                icon: <Pencil />,
                // AppLink's two paths: the app proposes the visit, the browser opens the
                // dialog over this page.
                onSelect: () => { if (!proposeVisit(editPath)) navigate(editPath, { state: over(location) }) },
              },
              { label: t('recipe.addPhoto'), icon: <ImagePlus />, onSelect: () => fileRef.current?.click() },
              !!manualCollections.length && {
                label: t('collections.addTo'),
                icon: <FolderPlus />,
                items: manualCollections.map((c) => {
                  const member = recipe.collections.some((rc) => rc.id === c.id)
                  return {
                    label: c.name,
                    checked: member,
                    keepOpen: true,
                    onSelect: async () => {
                      await kitchen.setMembership(c.id, recipe.id, !member)
                      invalidate()
                      void qc.invalidateQueries({ queryKey: ['kitchen', 'collections'] })
                    },
                  }
                }),
              },
              'separator',
              { label: t('share.create'), icon: <Link2 />, onSelect: () => void share() },
              !!recipe.share_links && {
                label: t('share.revoke', { count: recipe.share_links }),
                icon: <Link2Off />,
                onSelect: async () => { await kitchen.unshare(recipe.id); invalidate(); toast.success(t('share.revoked')) },
              },
              ...RECIPE_EXPORTS.map(({ format, labelKey }) => ({
                label: t(labelKey), icon: format === 'json' ? <Download /> : <FileText />, onSelect: () => void exportAs(format),
              })),
              !isNativeApp() && { label: t('recipe.print'), icon: <Printer />, onSelect: () => window.print() },
              'separator',
              { label: t('review.menu'), icon: <Wand2 />, onSelect: () => setReviewOpen(true) },
              {
                label: t('aiTags.menu'),
                icon: <Tags />,
                disabled: !!aiBusy,
                onSelect: () => void runAi('tags', async () => {
                  const res = await kitchen.suggestTags(recipe.id, true)
                  invalidate()
                  toast.success(res.tags.length ? t('aiTags.added', { tags: res.tags.join(', ') }) : t('aiTags.none'))
                }),
              },
              ...TRANSLATION_LANGUAGES.filter((lang) => lang !== recipe.language).map((lang) => ({
                label: t('translate.menu', { language: t(`translate.languages.${lang}`) }),
                icon: <Languages />,
                disabled: !!aiBusy,
                onSelect: () => void translateTo(lang),
              })),
              {
                label: t('linkSteps.menu'),
                icon: <Sparkles />,
                disabled: !!aiBusy,
                onSelect: () => void runAi('link', async () => {
                  await kitchen.linkSteps(recipe.id)
                  invalidate()
                  toast.success(t('linkSteps.done'))
                }),
              },
              'separator',
              { label: t('common.delete'), icon: <Trash2 />, destructive: true, onSelect: () => void confirmDelete() },
            ]}
          >
            <Button size="icon-sm" variant="outline" aria-label={t('common.more')}><MoreHorizontal /></Button>
          </NativeMenu>
        </div>
      </div>
      <input
        ref={fileRef}
        type="file"
        accept="image/*"
        className="hidden"
        onChange={async (e) => {
          const file = e.target.files?.[0]
          e.target.value = ''
          if (!file) return
          try {
            await kitchen.uploadImage(recipe.id, file, !recipe.images.length)
            invalidate()
          } catch (err) {
            toast.error(errorText(err))
          }
        }}
      />

      <div className="grid gap-6 @2xl:grid-cols-[minmax(0,2fr)_minmax(0,3fr)]">
        <div className="grid content-start gap-2">
          <RecipeImage src={image} alt={recipe.name} seed={recipe.name} className="aspect-[4/3] w-full rounded-2xl shadow-md ring-1 ring-black/5 dark:ring-white/10" />
          {recipe.images.length > 1 && (
            <div className="no-print flex gap-2 overflow-x-auto">
              {recipe.images.map((img, i) => (
                <div key={img.id} className="group relative shrink-0">
                  <button type="button" onClick={() => setImageIndex(i)} aria-label={t('recipe.showPhoto', { n: i + 1 })} aria-current={i === imageIndex || undefined} className={cn('overflow-hidden rounded-md ring-offset-2', i === imageIndex && 'ring-2 ring-primary')}>
                    <img src={img.url} alt="" className="size-14 object-cover" />
                  </button>
                  <div className="absolute -top-1 -end-1 hidden gap-0.5 group-hover:flex">
                    {i > 0 && (
                      <button type="button" title={t('recipe.makeCover')} aria-label={t('recipe.makeCover')} className="rounded-full bg-background p-0.5 shadow" onClick={async () => { await kitchen.setCover(recipe.id, img.id); setImageIndex(0); invalidate() }}>
                        <Star className="size-3" />
                      </button>
                    )}
                    <button type="button" title={t('common.delete')} aria-label={t('common.delete')} className="rounded-full bg-background p-0.5 shadow" onClick={async () => { await kitchen.deleteImage(recipe.id, img.id); setImageIndex(0); invalidate() }}>
                      <Trash2 className="size-3" />
                    </button>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>

        <div className="grid content-start gap-3">
          <div className="flex items-start justify-between gap-3">
            {/* The app's title bar says "Library", so there the recipe name is the page's one h1. */}
            <NameHeading className="flex-1 text-2xl font-bold tracking-tight sm:text-3xl" dir={contentDir ?? 'auto'} lang={active?.lang}>{shown.name}</NameHeading>
            <Button
              variant="ghost"
              size="icon"
              className="no-print shrink-0"
              role="switch"
              aria-checked={recipe.user.favorite}
              aria-label={t('library.favorite')}
              onClick={() => meta.mutate({ favorite: !recipe.user.favorite })}
            >
              <Heart className={cn('size-5', recipe.user.favorite && 'fill-rose-500 text-rose-500')} />
            </Button>
          </div>
          {translations.length > 0 && (
            <div className="no-print flex flex-wrap items-center gap-2 text-sm">
              <div className="inline-flex rounded-lg border p-0.5" role="group" aria-label={t('translate.label')}>
                <Button size="xs" variant={active ? 'ghost' : 'secondary'} aria-pressed={!active} onClick={() => setShownLang(null)}>{t('translate.original')}</Button>
                {translations.map((tr) => (
                  <Button key={tr.lang} size="xs" variant={shownLang === tr.lang ? 'secondary' : 'ghost'} aria-pressed={shownLang === tr.lang} onClick={() => setShownLang(tr.lang)}>
                    {t(`translate.languages.${tr.lang}`)}
                  </Button>
                ))}
              </div>
              {active?.stale && (
                <span className="text-xs text-amber-700 dark:text-amber-400">
                  {t('translate.stale')}{' '}
                  <button type="button" className="text-primary hover:underline" disabled={!!aiBusy} onClick={() => void translateTo(active.lang)}>{t('translate.redo')}</button>
                </span>
              )}
              {active && (
                <button
                  type="button"
                  className="text-xs text-muted-foreground hover:underline"
                  onClick={async () => {
                    try {
                      await kitchen.deleteTranslation(recipe.id, active.lang)
                      setShownLang(null)
                      invalidate()
                    } catch (err) {
                      toast.error(errorText(err))
                    }
                  }}
                >
                  {t('translate.remove')}
                </button>
              )}
            </div>
          )}
          {shown.description && <p className="text-muted-foreground" dir={contentDir ?? 'auto'} lang={active?.lang}>{shown.description}</p>}
          {/* Columns from the column's width, not the window's: the two-column layout leaves a narrow main column on a foldable. */}
          <div className="@container">
            <div className="grid grid-cols-2 gap-2 @xl:grid-cols-4">
              {recipe.total_minutes ? <StatTile icon={<Clock />} tone="sky" label={t('recipe.totalTime')} value={minutesLabel(recipe.total_minutes)} /> : null}
              {isoToMinutes(recipe.prep_time) ? <StatTile icon={<Timer />} tone="violet" label={t('recipe.prep')} value={minutesLabel(isoToMinutes(recipe.prep_time))} /> : null}
              <StatTile icon={<Users />} tone="emerald" label={t('recipe.servings')} value={String(target)} />
              {recipe.nutrition?.per_serving.calories ? (
                <StatTile icon={<Flame />} tone="orange" label={t('nutrition.perServing')} value={t('library.kcal', { value: Math.round(recipe.nutrition.per_serving.calories) })} />
              ) : null}
            </div>
          </div>
          <div className="flex flex-wrap items-center gap-x-4 gap-y-2 text-sm">
            <div className="no-print"><Rating value={recipe.user.rating} onChange={(v) => meta.mutate({ rating: v })} /></div>
            {recipe.user.cook_count > 0 && (
              <span className="text-muted-foreground">{t('recipe.cookedTimes', { count: recipe.user.cook_count, date: recipe.user.last_cooked })}</span>
            )}
            {recipe.source_url && (
              <ExternalLink href={recipe.source_url} className="no-print inline-flex items-center gap-1 text-primary hover:underline">
                <ExternalLinkIcon className="size-3.5" />{t('recipe.source')}
              </ExternalLink>
            )}
            {recipe.source_kind === 'upload' && (
              <span className="text-muted-foreground" data-testid="upload-source">
                {t('recipe.fromUploadedVideo')}
                {recipe.source_file_name && <> · <bdi dir="auto">{recipe.source_file_name}</bdi></>}
              </span>
            )}
            <CreatorCredit creator={recipe.creator} />
            <BasedOnCredit basedOn={recipe.based_on} />
          </div>
          {recipe.kosher && <KosherPanel info={recipe.kosher} busy={setKosher.isPending} onChange={(v) => setKosher.mutate(v)} />}
          <TagPills
            tags={recipe.tags}
            dir={contentDir}
            busy={setTags.isPending}
            onAdd={(name) => {
              if (recipe.tags.some((tag) => tag.toLowerCase() === name.toLowerCase())) return
              setTags.mutate([...recipe.tags, name])
            }}
          />
          <Textarea
            className="no-print"
            rows={2}
            aria-label={t('recipe.noteLabel')}
            placeholder={t('recipe.notePlaceholder')}
            value={note ?? recipe.user.note}
            onChange={(e) => setNote(e.target.value)}
            onBlur={() => { if (note !== null && note !== recipe.user.note) meta.mutate({ note }) }}
          />
        </div>
      </div>

      <div className="mt-6 grid gap-6 @2xl:grid-cols-[minmax(0,2fr)_minmax(0,3fr)]">
        {/* Two columns once the content area, not the window, is wide enough: the browser's sidebar takes its
            share. Beside the steps the list stays in view while they scroll, unless the window is too short (a landscape
            phone) for a box that scrolls on its own. */}
        <Card
          className="h-fit @2xl:tall:sticky @2xl:tall:top-4 @2xl:tall:max-h-[calc(100svh-6rem)] @2xl:tall:overflow-y-auto"
        >
          <CardHeader className="gap-3">
            <CardTitle><SectionHeading>{t('recipe.ingredients')}</SectionHeading></CardTitle>
            <div className="no-print flex flex-wrap items-center gap-2">
              <ServingsStepper value={target} onChange={setServings} />
              <span className="text-sm text-muted-foreground">{t('recipe.servingsLabel', { count: target })}</span>
              <UnitToggle value={units} onChange={setUnits} />
            </div>
            {servings !== null && recipe.base_servings && servings !== recipe.base_servings && (
              <p className="no-print text-xs text-muted-foreground">
                {t('recipe.scaledFrom', { count: recipe.base_servings })}{' '}
                <button type="button" className="text-primary hover:underline" onClick={() => setServings(null)}>{t('recipe.reset')}</button>
              </p>
            )}
          </CardHeader>
          <CardContent className="grid gap-3">
            <IngredientList
              ingredients={shown.ingredients}
              dir={contentDir}
              checked={checked}
              onToggle={(p) => setChecked((s) => { const n = new Set(s); if (n.has(p)) n.delete(p); else n.add(p); return n })}
              onSubstitute={setSubstitute}
            />
            <div className="no-print flex flex-wrap gap-2 pt-1">
              <Button size="sm" variant="outline" onClick={() => void addToShopping(false)}><ListPlus className="size-4" />{t('recipe.addAll')}</Button>
              {checked.size > 0 && missing.length > 0 && (
                <Button size="sm" variant="outline" onClick={() => void addToShopping(true)}>
                  <Copy className="size-4" />{t('recipe.addMissing', { count: missing.length })}
                </Button>
              )}
            </div>
            <p className="no-print text-xs text-muted-foreground">{t('recipe.checkHint')}</p>
          </CardContent>
        </Card>

        <div className="grid content-start gap-6">
          <Card>
            <CardHeader><CardTitle><SectionHeading>{t('recipe.steps')}</SectionHeading></CardTitle></CardHeader>
            <CardContent>
              {recipe.steps.length ? <StepList steps={shown.steps} ingredients={shown.ingredients} recipeName={shown.name} dir={contentDir} sourceUrl={recipe.source_url} /> : <p className="text-sm text-muted-foreground">{t('recipe.noSteps')}</p>}
            </CardContent>
          </Card>
          <Card>
            <CardHeader><CardTitle><SectionHeading>{t('nutrition.title')}</SectionHeading></CardTitle></CardHeader>
            <CardContent>
              <NutritionPanel
                nutrition={recipe.nutrition}
                servings={target}
                onSave={async (v) => { await kitchen.setNutrition(recipe.id, v); invalidate() }}
                onReset={async () => { await kitchen.resetNutrition(recipe.id); invalidate() }}
              />
            </CardContent>
          </Card>
        </div>
      </div>

      <CookedDialog recipe={recipe} servings={target} open={cookedOpen} onClose={() => setCookedOpen(false)} />
      <ReviewDialog recipeId={recipe.id} open={reviewOpen} onClose={() => setReviewOpen(false)} />
      <SubstituteDialog ingredient={substitute} recipeId={recipe.id} onClose={() => setSubstitute(null)} />
      {confirmDialog}
      {aiBusy && (
        <div className="no-print fixed bottom-4 end-4 flex items-center gap-2 rounded-full border bg-popover px-3 py-1.5 text-sm shadow-lg">
          <Loader2 className="size-4 animate-spin" />{t('souschef.thinking')}
        </div>
      )}
    </div>
  )
}
