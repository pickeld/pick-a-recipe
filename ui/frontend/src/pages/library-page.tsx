import { useEffect, useMemo, useState } from 'react'
import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { useSearchParams } from 'react-router-dom'
import { BookOpen, Download, Flame, FolderHeart, Heart, History, Import, Pencil, Plus, Search, SlidersHorizontal, Sparkles, Trash2 } from 'lucide-react'
import { toast } from 'sonner'

import { kitchen, type Collection, type ListParams, type RecipeSummary } from '@/lib/kitchen'
import { KOSHER_VALUES, type KosherValue } from '@/lib/kosher'
import { appNavigate } from '@/lib/native/navigation'
import { platform } from '@/lib/platform'
import {
  EMPTY_FILTER, SORTS, SOURCE_KINDS, describeRules, fromSmartFilter, toSmartFilter,
  type LibraryFilter, type Rule, type SmartFilter, type SourceKind, type TagState,
} from '@/lib/smart-collections'
import { tagTone } from '@/lib/tag-color'
import { cn } from '@/lib/utils'
import { AppLink } from '@/components/app-link'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { useNativeConfirm } from '@/components/ui/native-confirm'
import { NativeSelect } from '@/components/ui/native-select'
import { Skeleton } from '@/components/ui/skeleton'
import { ChipsInput, EmptyState, Minutes, PageHeader, Rating, RecipeImage, errorText } from '@/components/kitchen/bits'
import { KosherBadge } from '@/components/kitchen/kosher'
import { EMPTY_EDITOR, RecipeEditor, valuesToPatch } from '@/components/kitchen/recipe-editor'

const PAGE = 48
const TIMES = [15, 30, 45, 60, 90] as const
const RATINGS = [1, 2, 3, 4, 5] as const

function useDebounced<T>(value: T, ms = 250): T {
  const [v, setV] = useState(value)
  useEffect(() => {
    const id = setTimeout(() => setV(value), ms)
    return () => clearTimeout(id)
  }, [value, ms])
  return v
}

export function RecipeCard({ recipe }: { recipe: RecipeSummary }) {
  const { t } = useTranslation()
  return (
    <AppLink to={`/library/${recipe.id}`} className="group flex h-full flex-col gap-2.5 rounded-2xl focus-visible:outline-none">
      {/* The name comes first in the DOM, so a screen reader says it before the photo's time and calorie chips; order-first keeps the photo on top */}
      <div className="flex flex-1 flex-col gap-1 px-0.5">
        <h3 className="line-clamp-2 font-semibold leading-snug" dir="auto">{recipe.name}</h3>
        <KosherBadge info={recipe.kosher} hideUnknown className="self-start" />
        {(recipe.rating || recipe.tags.length > 0) && (
          <div className="flex min-w-0 items-center gap-2 text-xs text-muted-foreground">
            {recipe.rating ? <Rating value={recipe.rating} size="sm" /> : null}
            {recipe.tags.length > 0 && <span className="truncate" dir="auto">{recipe.tags.slice(0, 3).join(' · ')}</span>}
          </div>
        )}
      </div>
      <div className="relative order-first aspect-[4/3] overflow-hidden rounded-2xl bg-muted shadow-sm ring-1 ring-black/5 transition-shadow group-hover:shadow-lg group-focus-visible:ring-2 group-focus-visible:ring-ring dark:ring-white/10">
        <RecipeImage
          src={recipe.image_url}
          alt=""
          seed={recipe.name}
          className="size-full transition-transform duration-300 ease-out group-hover:scale-105 motion-reduce:transition-none motion-reduce:group-hover:scale-100"
        />
        {recipe.favorite && (
          <span className="absolute top-2 end-2 grid size-8 place-items-center rounded-full bg-background/90 shadow-sm backdrop-blur">
            <Heart className="size-4 fill-rose-500 text-rose-500" aria-label={t('library.favorite')} />
          </span>
        )}
        {(recipe.total_minutes || recipe.calories) ? (
          <div className="absolute bottom-2 start-2 flex flex-wrap gap-1.5 text-xs font-medium">
            {recipe.total_minutes ? <Minutes value={recipe.total_minutes} className="rounded-full bg-background/90 px-2 py-0.5 text-foreground shadow-sm backdrop-blur" /> : null}
            {recipe.calories ? (
              <span className="inline-flex items-center gap-1 rounded-full bg-background/90 px-2 py-0.5 shadow-sm backdrop-blur">
                <Flame className="size-3.5 text-orange-500" />{t('library.kcal', { value: Math.round(recipe.calories) })}
              </span>
            ) : null}
          </div>
        ) : null}
      </div>
    </AppLink>
  )
}

function CollectionsDialog({ open, onOpenChange, onPick }: { open: boolean; onOpenChange: (v: boolean) => void; onPick: (c: Collection) => void }) {
  const { t } = useTranslation()
  const qc = useQueryClient()
  const { data } = useQuery({ queryKey: ['kitchen', 'collections'], queryFn: kitchen.collections, enabled: open })
  const [name, setName] = useState('')
  const refresh = () => qc.invalidateQueries({ queryKey: ['kitchen', 'collections'] })
  const create = useMutation({
    mutationFn: () => kitchen.createCollection(name),
    onSuccess: () => { setName(''); void refresh() },
    onError: (e) => toast.error(errorText(e)),
  })
  const remove = useMutation({
    mutationFn: (id: number) => kitchen.deleteCollection(id),
    onSuccess: () => void refresh(),
  })
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogHeader><DialogTitle>{t('collections.title')}</DialogTitle></DialogHeader>
        <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); if (name.trim()) create.mutate() }}>
          <Input value={name} onChange={(e) => setName(e.target.value)} placeholder={t('collections.newName')} />
          <Button type="submit" disabled={!name.trim() || create.isPending}><Plus className="size-4" />{t('common.add')}</Button>
        </form>
        <ul className="divide-y">
          {data?.collections.map((c) => (
            <li key={c.id} className="flex items-center justify-between gap-2 py-2">
              <button type="button" className="flex min-w-0 items-center gap-1.5 text-start hover:underline" onClick={() => { onPick(c); onOpenChange(false) }}>
                {c.smart && <Sparkles className="size-4 shrink-0 text-primary" aria-label={t('smart.badge')} />}
                <span dir="auto" className="truncate">{c.name}</span>
                <span className="text-xs text-muted-foreground">({c.count})</span>
              </button>
              <Button variant="ghost" size="icon-sm" aria-label={t('common.delete')} onClick={() => remove.mutate(c.id)}>
                <Trash2 className="size-4" />
              </Button>
            </li>
          ))}
          {data && !data.collections.length && <li className="py-2 text-sm text-muted-foreground">{t('collections.empty')}</li>}
        </ul>
      </DialogContent>
    </Dialog>
  )
}

function NameDialog({ open, onOpenChange, title, hint, initial, submitLabel, onSubmit }: {
  open: boolean
  onOpenChange: (v: boolean) => void
  title: string
  hint?: string
  initial: string
  submitLabel: string
  onSubmit: (name: string) => Promise<unknown>
}) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogHeader><DialogTitle>{title}</DialogTitle></DialogHeader>
        {hint && <p className="text-sm text-muted-foreground">{hint}</p>}
        <NameForm initial={initial} submitLabel={submitLabel} onSubmit={onSubmit} onDone={() => onOpenChange(false)} />
      </DialogContent>
    </Dialog>
  )
}

/** Mounted with each opening of its dialog, so it starts from `initial` every time. */
function NameForm({ initial, submitLabel, onSubmit, onDone }: {
  initial: string
  submitLabel: string
  onSubmit: (name: string) => Promise<unknown>
  onDone: () => void
}) {
  const { t } = useTranslation()
  const [name, setName] = useState(initial)
  const [busy, setBusy] = useState(false)
  const submit = async () => {
    setBusy(true)
    try {
      await onSubmit(name.trim())
      onDone()
    } catch (e) {
      toast.error(errorText(e))
    } finally {
      setBusy(false)
    }
  }
  return (
    <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); if (name.trim()) void submit() }}>
      <Input value={name} onChange={(e) => setName(e.target.value)} placeholder={t('smart.name')} aria-label={t('smart.name')} maxLength={120} autoFocus />
      <Button type="submit" disabled={!name.trim() || busy}>{submitLabel}</Button>
    </form>
  )
}

function useRuleText(): (rule: Rule) => string {
  const { t } = useTranslation()
  return (rule) => {
    switch (rule.key) {
      case 'favorites': return t('smart.rules.favorites')
      case 'kosher': return t('smart.rules.kosher', { value: t(`kosher.values.${rule.value}`) })
      case 'source': return t('smart.rules.source', { value: t(`smart.sources.${rule.value}`) })
      case 'sort': return t('smart.rules.sort', { value: t(`library.sorts.${rule.value}`) })
      default: return t(`smart.rules.${rule.key}`, { value: rule.value })
    }
  }
}

function SmartCollectionBar({ collection, onEditRules, onRename, onDelete }: {
  collection: Collection & { filter: SmartFilter }
  onEditRules: () => void
  onRename: () => void
  onDelete: () => void
}) {
  const { t } = useTranslation()
  const ruleText = useRuleText()
  const rules = describeRules(collection.filter)
  return (
    <Card className="mb-4 gap-2 p-4" role="region" aria-label={collection.name}>
      <div className="flex flex-wrap items-center gap-2">
        <Sparkles className="size-4 text-primary" />
        <h2 className="font-semibold" dir="auto">{collection.name}</h2>
        <Badge variant="secondary">{t('smart.badge')}</Badge>
        <div className="ms-auto flex flex-wrap gap-1.5">
          <Button size="xs" variant="outline" onClick={onEditRules}><SlidersHorizontal className="size-3.5" />{t('smart.editRules')}</Button>
          <Button size="xs" variant="outline" onClick={onRename}><Pencil className="size-3.5" />{t('smart.rename')}</Button>
          <Button size="xs" variant="outline" onClick={onDelete}><Trash2 className="size-3.5" />{t('common.delete')}</Button>
        </div>
      </div>
      <ul className="flex flex-wrap gap-1.5" aria-label={t('smart.rulesTitle')}>
        {rules.length ? rules.map((rule, i) => (
          <li key={i}><Badge variant="outline" dir="auto">{ruleText(rule)}</Badge></li>
        )) : <li className="text-sm text-muted-foreground">{t('smart.noRules')}</li>}
      </ul>
    </Card>
  )
}

const isSmart = (c: Collection | null | undefined): c is Collection & { filter: SmartFilter } => !!c?.smart && !!c.filter
const isSource = (v: string | null): v is SourceKind => !!v && (SOURCE_KINDS as readonly string[]).includes(v)

export function LibraryPage() {
  const { t } = useTranslation()
  const [params, setParams] = useSearchParams()
  const [query, setQuery] = useState(params.get('q') ?? '')
  const q = useDebounced(query)
  const [sort, setSort] = useState<string>(params.get('sort') ?? 'newest')
  const [favorites, setFavorites] = useState(params.get('favorites') === '1')
  const [maxTime, setMaxTime] = useState<number | null>(Number(params.get('max_time')) || null)
  // A link from a recipe's tag arrives as ?tag=<name> (repeatable) and filters to recipes with it.
  const [tagStates, setTagStates] = useState<Record<string, TagState>>(() =>
    Object.fromEntries(params.getAll('tag').filter(Boolean).map((name) => [name, 'include' as const])))
  const [excludeFoods, setExcludeFoods] = useState<string[]>([])
  const [collection, setCollection] = useState<number | null>(Number(params.get('collection')) || null)
  const [kosher, setKosher] = useState<KosherValue | null>(() => {
    const v = params.get('kosher') as KosherValue | null
    return v && KOSHER_VALUES.includes(v) ? v : null
  })
  const [showFilters, setShowFilters] = useState(() => params.has('tag'))
  const [limit, setLimit] = useState(PAGE)
  const [editorOpen, setEditorOpen] = useState(false)
  const [collectionsOpen, setCollectionsOpen] = useState(false)
  const [minRating, setMinRating] = useState<number | null>(() => {
    const v = Number(params.get('min_rating'))
    return v >= 1 && v <= 5 ? v : null
  })
  const [creator, setCreator] = useState<string | null>(params.get('creator') || null)
  const [source, setSource] = useState<SourceKind | null>(() => {
    const v = params.get('source')
    return isSource(v) ? v : null
  })
  const [saveOpen, setSaveOpen] = useState(false)
  const [renameOpen, setRenameOpen] = useState(false)
  // The smart collection whose rules the filter controls are changing, if any.
  const [editing, setEditing] = useState<Collection | null>(null)
  // A link to a smart collection without a sort shows it in the collection's own order.
  const [adoptSort, setAdoptSort] = useState(!params.has('sort'))
  const qc = useQueryClient()
  const [confirm, confirmDialog] = useNativeConfirm()

  useEffect(() => {
    const next = new URLSearchParams()
    if (q) next.set('q', q)
    if (sort !== 'newest') next.set('sort', sort)
    if (favorites) next.set('favorites', '1')
    if (maxTime) next.set('max_time', String(maxTime))
    if (collection) next.set('collection', String(collection))
    if (kosher) next.set('kosher', kosher)
    if (minRating) next.set('min_rating', String(minRating))
    if (creator) next.set('creator', creator)
    if (source) next.set('source', source)
    for (const [name, state] of Object.entries(tagStates)) if (state === 'include') next.append('tag', name)
    setParams(next, { replace: true })
    setLimit(PAGE)
  }, [q, sort, favorites, maxTime, collection, kosher, minRating, creator, source, tagStates, setParams])

  const listParams: ListParams = useMemo(() => ({
    q,
    sort,
    favorites,
    max_time: maxTime ?? undefined,
    collection: collection ?? undefined,
    kosher: kosher ?? undefined,
    min_rating: minRating ?? undefined,
    creator: creator ?? undefined,
    source: source ?? undefined,
    tags: Object.entries(tagStates).filter(([, s]) => s === 'include').map(([n]) => n),
    exclude_tags: Object.entries(tagStates).filter(([, s]) => s === 'exclude').map(([n]) => n),
    exclude_ingredients: excludeFoods,
    limit,
  }), [q, sort, favorites, maxTime, collection, kosher, minRating, creator, source, tagStates, excludeFoods, limit])

  const { data, isLoading, isFetching, error, isPlaceholderData } = useQuery({
    queryKey: ['kitchen', 'recipes', listParams],
    queryFn: () => kitchen.listRecipes(listParams),
    placeholderData: keepPreviousData,
  })
  const { data: tags } = useQuery({ queryKey: ['kitchen', 'tags'], queryFn: kitchen.tags })
  const { data: collections } = useQuery({ queryKey: ['kitchen', 'collections'], queryFn: kitchen.collections })
  const { data: creators } = useQuery({ queryKey: ['kitchen', 'creators'], queryFn: kitchen.creators })
  const current = collections?.collections.find((c) => c.id === collection)
  const smartCurrent = isSmart(current) ? current : null

  const currentFilter: LibraryFilter = { q: query, sort, favorites, maxTime, tagStates, excludeFoods, kosher, minRating, creator, source }
  const applyFilter = (f: LibraryFilter) => {
    setQuery(f.q)
    setSort(f.sort)
    setFavorites(f.favorites)
    setMaxTime(f.maxTime)
    setTagStates(f.tagStates)
    setExcludeFoods(f.excludeFoods)
    setKosher(f.kosher)
    setMinRating(f.minRating)
    setCreator(f.creator)
    setSource(f.source)
  }
  // A smart collection opens on exactly its rules, in its own order.
  const openCollection = (c: Collection | null) => {
    setEditing(null)
    setAdoptSort(false)
    if (isSmart(c)) applyFilter({ ...EMPTY_FILTER, sort: c.filter.sort })
    setCollection(c?.id ?? null)
  }
  if (adoptSort && smartCurrent) {
    setAdoptSort(false)
    setSort(smartCurrent.filter.sort)
  }

  const refreshCollections = () => qc.invalidateQueries({ queryKey: ['kitchen', 'collections'] })
  const saveSmart = async (name: string) => {
    const { id } = await kitchen.createCollection(name, '', toSmartFilter(currentFilter))
    await refreshCollections()
    toast.success(t('smart.saved'))
    applyFilter({ ...EMPTY_FILTER, sort: toSmartFilter(currentFilter).sort })
    setEditing(null)
    setCollection(id)
  }
  const saveRules = async () => {
    if (!editing) return
    const filter = toSmartFilter(currentFilter)
    try {
      await kitchen.updateCollection(editing.id, { filter })
    } catch (e) {
      toast.error(errorText(e))
      return
    }
    await refreshCollections()
    toast.success(t('smart.rulesSaved'))
    applyFilter({ ...EMPTY_FILTER, sort: filter.sort })
    setCollection(editing.id)
    setEditing(null)
  }
  const editRules = (c: Collection & { filter: SmartFilter }) => {
    applyFilter(fromSmartFilter(c.filter))
    setCollection(null)
    setEditing(c)
    setShowFilters(true)
  }
  const deleteSmart = async (c: Collection) => {
    const ok = await confirm({
      title: t('smart.deleteTitle', { name: c.name }),
      message: t('smart.deleteMessage'),
      confirmLabel: t('common.delete'),
      destructive: true,
      action: () => kitchen.deleteCollection(c.id),
    })
    if (!ok) return
    setCollection(null)
    await refreshCollections()
    toast.success(t('smart.deleted'))
  }

  const cycleTag = (name: string) =>
    setTagStates((s) => {
      const next = { ...s }
      if (!s[name]) next[name] = 'include'
      else if (s[name] === 'include') next[name] = 'exclude'
      else delete next[name]
      return next
    })

  const filtersActive = favorites || maxTime || collection || kosher || minRating || creator || source || excludeFoods.length || Object.keys(tagStates).length

  return (
    <div className="mx-auto max-w-7xl">
      <PageHeader
        title={t('library.title')}
        description={data ? t('library.count', { count: data.total }) : undefined}
        actions={
          <>
            <Button variant="outline" size="sm" asChild><AppLink to="/cook-log"><History className="size-4" />{t('nav.cookLog')}</AppLink></Button>
            <Button variant="outline" size="sm" onClick={() => setCollectionsOpen(true)}><FolderHeart className="size-4" />{t('collections.title')}</Button>
            <Button variant="outline" size="sm" onClick={() => void platform.download({ url: kitchen.libraryExportUrl() }).catch(() => toast.error(t('platform.downloadFailed')))}>
              <Download className="size-4" />{t('library.export')}
            </Button>
            <Button variant="outline" size="sm" asChild><AppLink to="/import"><Import className="size-4" />{t('nav.import')}</AppLink></Button>
            <Button size="sm" onClick={() => setEditorOpen(true)}><Plus className="size-4" />{t('library.new')}</Button>
          </>
        }
      />

      <div className="mb-3 flex flex-wrap items-center gap-2">
        <div className="relative min-w-56 flex-1">
          <Search className="pointer-events-none absolute start-2.5 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" />
          <Input value={query} onChange={(e) => setQuery(e.target.value)} placeholder={t('library.search')} aria-label={t('library.searchLabel')} className="ps-8" type="search" enterKeyHint="search" />
        </div>
        <NativeSelect
          value={sort}
          onValueChange={setSort}
          className="w-44"
          aria-label={t('library.sort')}
          options={SORTS.map((s) => ({ value: s, label: t(`library.sorts.${s}`) }))}
        />
        <Button variant={favorites ? 'default' : 'outline'} size="sm" onClick={() => setFavorites((f) => !f)} role="switch" aria-checked={favorites} aria-label={t('library.favoritesOnly')}>
          <Heart className={cn('size-4', favorites && 'fill-current')} />{t('library.favorites')}
        </Button>
        <Button variant={showFilters || filtersActive ? 'secondary' : 'outline'} size="sm" onClick={() => setShowFilters((s) => !s)} aria-expanded={showFilters}>
          <SlidersHorizontal className="size-4" />{t('library.filters')}
        </Button>
      </div>

      {showFilters && (
        <Card className="mb-4 gap-3 p-4">
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-sm text-muted-foreground">{t('library.maxTime')}</span>
            {TIMES.map((m) => (
              <Button key={m} size="xs" variant={maxTime === m ? 'default' : 'outline'} onClick={() => setMaxTime(maxTime === m ? null : m)}>
                {t('time.m', { count: m })}
              </Button>
            ))}
            {collections && collections.collections.length > 0 && (
              <NativeSelect
                value={collection ? String(collection) : 'all'}
                onValueChange={(v) => openCollection(collections.collections.find((c) => String(c.id) === v) ?? null)}
                size="sm"
                className="ms-auto w-48"
                options={[
                  { value: 'all', label: t('library.allCollections') },
                  ...collections.collections.map((c) => ({ value: String(c.id), label: c.smart ? `✦ ${c.name}` : c.name })),
                ]}
              />
            )}
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-sm text-muted-foreground">{t('kosher.filter')}</span>
            <NativeSelect
              value={kosher ?? 'all'}
              onValueChange={(v) => setKosher(v === 'all' ? null : (v as KosherValue))}
              size="sm"
              className="w-48"
              aria-label={t('kosher.filter')}
              options={[
                { value: 'all', label: t('kosher.filterAll') },
                ...KOSHER_VALUES.map((v) => ({ value: v, label: t(`kosher.values.${v}`) })),
              ]}
            />
            <NativeSelect
              value={minRating ? String(minRating) : 'all'}
              onValueChange={(v) => setMinRating(v === 'all' ? null : Number(v))}
              size="sm"
              className="w-40"
              aria-label={t('smart.minRating')}
              options={[
                { value: 'all', label: t('smart.anyRating') },
                ...RATINGS.map((n) => ({ value: String(n), label: t('smart.rules.minRating', { value: n }) })),
              ]}
            />
            <NativeSelect
              value={source ?? 'all'}
              onValueChange={(v) => setSource(isSource(v) ? v : null)}
              size="sm"
              className="w-44"
              aria-label={t('smart.source')}
              options={[
                { value: 'all', label: t('smart.allSources') },
                ...SOURCE_KINDS.map((v) => ({ value: v, label: t(`smart.sources.${v}`) })),
              ]}
            />
            {creators && creators.creators.length > 0 && (
              <NativeSelect
                value={creator ?? 'all'}
                onValueChange={(v) => setCreator(v === 'all' ? null : v)}
                size="sm"
                className="w-48"
                aria-label={t('smart.creator')}
                options={[
                  { value: 'all', label: t('smart.allCreators') },
                  ...creators.creators.map((c) => ({ value: c.name, label: c.name })),
                ]}
              />
            )}
          </div>
          {tags && tags.tags.length > 0 && (
            <div>
              <p className="mb-1.5 text-xs text-muted-foreground">{t('library.tagsHint')}</p>
              <div className="flex flex-wrap gap-1.5">
                {/* A tag picked from a recipe stays on the list, and can be switched off, even when it is not among the most used. */}
                {[...tags.tags.slice(0, 40), ...Object.keys(tagStates)
                  .filter((name) => !tags.tags.slice(0, 40).some((tag) => tag.name === name))
                  .map((name) => ({ name, count: tags.tags.find((tag) => tag.name === name)?.count ?? 0 }))].map((tag) => {
                  const state = tagStates[tag.name]
                  return (
                    <button key={tag.name} type="button" onClick={() => cycleTag(tag.name)} aria-pressed={state === 'include'}>
                      <Badge
                        variant={state === 'include' ? 'default' : state === 'exclude' ? 'destructive' : 'outline'}
                        className={cn('cursor-pointer', !state && cn('border-transparent', tagTone(tag.name)), state === 'exclude' && 'line-through')}
                      >
                        {tag.name} <span className="opacity-60">{tag.count}</span>
                      </Badge>
                    </button>
                  )
                })}
              </div>
            </div>
          )}
          <div className="grid gap-1.5">
            <span className="text-xs text-muted-foreground">{t('library.excludeIngredients')}</span>
            <ChipsInput value={excludeFoods} onChange={setExcludeFoods} placeholder={t('library.excludeHint')} />
          </div>
          <div className="flex flex-wrap items-center gap-2 border-t pt-3">
            {editing ? (
              <>
                <span className="text-sm text-muted-foreground" dir="auto">{t('smart.editing', { name: editing.name })}</span>
                <Button size="sm" className="ms-auto" onClick={() => void saveRules()}><Sparkles className="size-4" />{t('smart.saveRules')}</Button>
                <Button size="sm" variant="outline" onClick={() => openCollection(editing)}>{t('common.cancel')}</Button>
              </>
            ) : (
              <Button size="sm" variant="outline" className="ms-auto" onClick={() => setSaveOpen(true)} disabled={!!collection}>
                <Sparkles className="size-4" />{t('smart.save')}
              </Button>
            )}
          </div>
        </Card>
      )}

      {smartCurrent && (
        <SmartCollectionBar
          collection={smartCurrent}
          onEditRules={() => editRules(smartCurrent)}
          onRename={() => setRenameOpen(true)}
          onDelete={() => void deleteSmart(smartCurrent)}
        />
      )}

      {/* A failed refetch keeps the saved list on screen, as when the server is unreachable */}
      {error && (!data || isPlaceholderData) ? (
        <p className="text-destructive">{errorText(error)}</p>
      ) : isLoading ? (
        <div className="grid grid-cols-2 gap-x-4 gap-y-6 sm:grid-cols-3 lg:grid-cols-4 xl:grid-cols-5">
          {Array.from({ length: 10 }, (_, i) => (
            <div key={i} className="grid gap-2.5">
              <Skeleton className="aspect-[4/3] rounded-2xl" />
              <Skeleton className="h-4 w-3/4" />
            </div>
          ))}
        </div>
      ) : data && data.items.length ? (
        <>
          <div className={cn('grid grid-cols-2 gap-x-4 gap-y-6 sm:grid-cols-3 lg:grid-cols-4 xl:grid-cols-5', isFetching && 'opacity-70')}>
            {data.items.map((r) => <RecipeCard key={r.id} recipe={r} />)}
          </div>
          {data.total > data.items.length && (
            <div className="mt-6 flex justify-center">
              <Button variant="outline" onClick={() => setLimit((l) => l + PAGE)} disabled={isFetching}>{t('library.more')}</Button>
            </div>
          )}
        </>
      ) : (
        <EmptyState icon={<BookOpen />} title={q || filtersActive ? t('library.noMatches') : t('library.empty')}>
          {!q && !filtersActive && t('library.emptyHint')}
        </EmptyState>
      )}

      <RecipeEditor
        open={editorOpen}
        onOpenChange={setEditorOpen}
        title={t('library.new')}
        initial={EMPTY_EDITOR}
        onSubmit={async (v) => {
          const recipe = await kitchen.createRecipe({ ...valuesToPatch(v), name: v.name, ingredients: valuesToPatch(v).ingredients ?? [], steps: valuesToPatch(v).steps ?? [] })
          toast.success(t('library.created'))
          appNavigate(`/library/${recipe.id}`)
        }}
      />
      <CollectionsDialog open={collectionsOpen} onOpenChange={setCollectionsOpen} onPick={openCollection} />
      <NameDialog
        open={saveOpen}
        onOpenChange={setSaveOpen}
        title={t('smart.saveTitle')}
        hint={t('smart.saveHint')}
        initial=""
        submitLabel={t('common.save')}
        onSubmit={saveSmart}
      />
      <NameDialog
        open={renameOpen}
        onOpenChange={setRenameOpen}
        title={t('smart.renameTitle')}
        initial={current?.name ?? ''}
        submitLabel={t('common.save')}
        onSubmit={async (name) => {
          if (!current) return
          await kitchen.updateCollection(current.id, { name })
          await refreshCollections()
          toast.success(t('smart.renamed'))
        }}
      />
      {confirmDialog}
    </div>
  )
}
