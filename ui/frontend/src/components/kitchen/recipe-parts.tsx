import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Minus, Pencil, Plus, RotateCcw } from 'lucide-react'

import { StepVideoLink } from '@/components/kitchen/step-video-link'
import { basedOnLink } from '@/lib/based-on'
import { countedShare, nutritionDisplay } from '@/lib/nutrition-display'
import { NUTRIENT_KEYS, type BasedOn, type Creator, type Ingredient, type Nutrients, type Nutrition, type Step, type UnitSystem } from '@/lib/kitchen'
import { ingredientText, stepServings } from '@/lib/kitchen-format'
import { cn } from '@/lib/utils'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Checkbox } from '@/components/kitchen/bits'
import { TimerChip } from '@/components/kitchen/timers'
import { ExternalLink } from '@/components/external-link'

/** "from @creator" for a recipe taken from a video; the name links to the creator's profile when known. */
export function CreatorCredit({ creator, className }: { creator: Creator | null | undefined; className?: string }) {
  const { t } = useTranslation()
  if (!creator?.name) return null
  const linkable = /^https?:\/\//i.test(creator.url)
  return (
    <span className={cn('text-muted-foreground', className)} data-testid="creator-credit">
      {t('recipe.fromCreator')}{' '}
      {linkable ? (
        <ExternalLink href={creator.url} dir="auto" className="text-primary hover:underline">{creator.name}</ExternalLink>
      ) : (
        <bdi>{creator.name}</bdi>
      )}
    </span>
  )
}

/** "Based on: <page> ↗", the creator's written recipe a video recipe was based on. */
export function BasedOnCredit({ basedOn, className }: { basedOn: BasedOn | null | undefined; className?: string }) {
  const { t } = useTranslation()
  const link = basedOnLink(basedOn)
  if (!link) return null
  return (
    <span className={cn('text-muted-foreground', className)} data-testid="based-on">
      {t('recipe.basedOn')}{' '}
      <ExternalLink href={link.href} title={link.shown} className="text-primary hover:underline">
        <bdi dir="auto">{link.label}</bdi> <span aria-hidden="true">↗</span>
      </ExternalLink>
    </span>
  )
}

export function ServingsStepper({ value, onChange }: { value: number; onChange: (v: number) => void }) {
  const { t } = useTranslation()
  const [draft, setDraft] = useState<string | null>(null)
  return (
    <div className="inline-flex items-center rounded-lg border">
      <Button variant="ghost" size="icon-sm" onClick={() => onChange(stepServings(value, -1))} aria-label={t('recipe.fewer')}>
        <Minus />
      </Button>
      <Input
        aria-label={t('recipe.servings')}
        className="h-7 w-14 border-0 text-center shadow-none focus-visible:ring-0 dark:bg-transparent"
        inputMode="decimal"
        value={draft ?? String(value)}
        onChange={(e) => setDraft(e.target.value)}
        onBlur={() => {
          const n = Number((draft ?? '').replace(',', '.'))
          if (draft !== null && Number.isFinite(n) && n > 0 && n <= 500) onChange(n)
          setDraft(null)
        }}
        onKeyDown={(e) => { if (e.key === 'Enter') (e.target as HTMLInputElement).blur() }}
      />
      <Button variant="ghost" size="icon-sm" onClick={() => onChange(stepServings(value, 1))} aria-label={t('recipe.more')}>
        <Plus />
      </Button>
    </div>
  )
}

export function UnitToggle({ value, onChange }: { value: UnitSystem; onChange: (v: UnitSystem) => void }) {
  const { t } = useTranslation()
  return (
    <div className="inline-flex rounded-lg border p-0.5" role="radiogroup" aria-label={t('recipe.units')}>
      {(['original', 'metric', 'us'] as const).map((u) => (
        <button
          key={u}
          type="button"
          role="radio"
          aria-checked={value === u}
          onClick={() => onChange(u)}
          className={cn('rounded-md px-2 py-0.5 text-xs', value === u ? 'bg-primary text-primary-foreground' : 'text-muted-foreground hover:bg-muted')}
        >
          {t(`recipe.unitSystems.${u}`)}
        </button>
      ))}
    </div>
  )
}

export function IngredientList({
  ingredients, checked, onToggle, highlight, onSubstitute, dir,
}: {
  ingredients: Ingredient[]
  checked?: Set<number>
  onToggle?: (position: number) => void
  highlight?: number[]
  onSubstitute?: (i: Ingredient) => void
  dir?: 'rtl' | 'ltr'
}) {
  const { t } = useTranslation()
  let section = ''
  return (
    <ul className="selectable grid gap-1" dir={dir}>
      {ingredients.map((i) => {
        const header = i.section && i.section !== section ? i.section : null
        section = i.section
        const { amount, rest } = ingredientText(i, dir)
        const done = checked?.has(i.position)
        return (
          <li key={i.position}>
            {header && <p className="mt-3 mb-1 text-xs font-semibold tracking-wide text-muted-foreground uppercase">{header}</p>}
            <div
              data-highlight={highlight?.includes(i.position) || undefined}
              className={cn('group flex items-start gap-2 rounded-md px-1 py-1', highlight?.includes(i.position) && 'bg-primary/10')}
            >
              {onToggle && <Checkbox className="mt-0.5" checked={!!done} onChange={() => onToggle(i.position)} label={i.raw} />}
              <span className={cn('flex-1 leading-snug', done && 'text-muted-foreground line-through')} dir={dir ?? 'auto'}>
                {amount && <span className="font-semibold tabular-nums">{amount} </span>}
                {rest}
                {i.optional && <span className="text-xs text-muted-foreground"> · {t('recipe.optional')}</span>}
              </span>
              {onSubstitute && (
                <button
                  type="button"
                  onClick={() => onSubstitute(i)}
                  className="no-print shrink-0 text-xs text-muted-foreground opacity-0 transition-opacity group-hover:opacity-100 focus:opacity-100 hover:text-primary"
                >
                  {t('recipe.substitute')}
                </button>
              )}
            </div>
          </li>
        )
      })}
    </ul>
  )
}

/**
 * The preparation as a line of stations: a numbered stop per step on one vertical line, with the step's
 * words and, under them, the ingredients it uses at the amounts of the serving count on screen.
 * `ingredients` are the recipe's (scaled, and translated when a translation is shown); a step's
 * `ingredient_refs` pick its own. A click (or the number, from the keyboard) picks a step: it stands out,
 * and its timers become buttons that start them. `sourceUrl` turns on "watch this step" for steps with a
 * start time (StepVideoLink).
 */
export function StepList({ steps, recipeName, dir, sourceUrl, ingredients = [] }: {
  steps: Step[]; recipeName: string; dir?: 'rtl' | 'ltr'; sourceUrl?: string; ingredients?: Ingredient[]
}) {
  const { t } = useTranslation()
  const [active, setActive] = useState<number | null>(null)
  let section = ''
  return (
    <ol className="selectable" dir={dir} data-testid="step-stations">
      {steps.map((s, idx) => {
        const header = s.section && s.section !== section ? s.section : null
        section = s.section
        const used = ingredients.filter((i) => s.ingredient_refs.includes(i.position))
        const on = active === s.position
        const toggle = () => setActive(on ? null : s.position)
        return (
          <li
            key={s.position}
            className="relative flow-root ps-10 pb-6 last:pb-0"
            data-testid="step-station"
            data-active={on || undefined}
            onClick={(e) => {
              // Links, buttons and a text selection keep their own meaning.
              if ((e.target as HTMLElement).closest('a, button') || window.getSelection()?.toString()) return
              toggle()
            }}
          >
            <div className={cn('relative -mx-2 -my-1.5 cursor-pointer rounded-lg px-2 py-1.5 transition-colors', on && 'bg-primary/5 ring-1 ring-primary/30')}>
              {/* The line runs from each dot to the next, through a section heading, and stops at the last dot. */}
              {header && (
                <p className="relative mb-2 text-xs font-semibold tracking-wide text-muted-foreground uppercase">
                  {idx > 0 && <span aria-hidden="true" className="absolute -start-[29px] top-0 -bottom-2 w-0.5 bg-border" />}
                  {header}
                </p>
              )}
              <div className="relative">
                {idx < steps.length - 1 && <span aria-hidden="true" className="absolute -start-[29px] top-3 -bottom-6 w-0.5 bg-border" />}
                <button
                  type="button"
                  aria-pressed={on}
                  aria-label={t('recipe.pickStep', { n: idx + 1 })}
                  onClick={toggle}
                  className={cn(
                    'absolute -start-10 top-0 flex size-6 items-center justify-center rounded-full bg-primary text-xs font-semibold text-primary-foreground outline-none transition-transform focus-visible:ring-2 focus-visible:ring-ring',
                    on && 'scale-125 ring-4 ring-primary/25',
                  )}
                >
                  {idx + 1}
                </button>
                <p className={cn('leading-relaxed', on && 'font-medium')} dir={dir ?? 'auto'}>{s.text}</p>
                {used.length > 0 && (
                  <ul className="mt-1.5 flex flex-wrap items-center text-sm" data-testid="station-ingredients">
                    {used.map((i) => {
                      const { amount, rest } = ingredientText(i, dir)
                      return (
                        <li key={i.position} className="not-first:before:mx-2 not-first:before:text-muted-foreground/50 not-first:before:content-['|']">
                          {amount && <span className="font-semibold tabular-nums">{amount} </span>}
                          <span className="text-muted-foreground">{rest}</span>
                        </li>
                      )
                    })}
                  </ul>
                )}
                {s.timers.length > 0 && (
                  <div className="no-print mt-1.5 flex flex-wrap gap-1.5">
                    {s.timers.map((timer, i) => <TimerChip key={i} timer={timer} recipe={recipeName} prominent={on} />)}
                  </div>
                )}
                <StepVideoLink sourceUrl={sourceUrl} startS={s.start_s} className="mt-1.5" />
              </div>
            </div>
          </li>
        )
      })}
    </ol>
  )
}

const UNITS: Record<string, string> = {
  calories: 'kcal', proteinContent: 'g', fatContent: 'g', carbohydrateContent: 'g',
  fiberContent: 'g', sugarContent: 'g', sodiumContent: 'mg', cholesterolContent: 'mg',
}

function round(v: number | undefined) {
  if (v === undefined || v === null) return '–'
  return v >= 10 ? String(Math.round(v)) : String(Math.round(v * 10) / 10)
}

const MACROS = [
  { key: 'proteinContent', kcalPerGram: 4, color: 'bg-emerald-500' },
  { key: 'carbohydrateContent', kcalPerGram: 4, color: 'bg-amber-400' },
  { key: 'fatContent', kcalPerGram: 9, color: 'bg-rose-400' },
] as const

function hasSplit(values: Nutrients): boolean {
  return MACROS.some((m) => (values[m.key] ?? 0) > 0)
}

function MacroSplit({ values }: { values: Nutrients }) {
  const { t } = useTranslation()
  const parts = MACROS.map((m) => ({ ...m, grams: values[m.key] ?? 0, kcal: (values[m.key] ?? 0) * m.kcalPerGram }))
  const sum = parts.reduce((s, p) => s + p.kcal, 0)
  if (!hasSplit(values)) return null
  return (
    <div className="grid gap-2">
      <div className="flex h-2.5 overflow-hidden rounded-full bg-muted" role="img" aria-label={parts.map((p) => `${t(`nutrition.keys.${p.key}`)} ${Math.round((p.kcal / sum) * 100)}%`).join(', ')}>
        {parts.map((p) => p.kcal > 0 && <div key={p.key} className={p.color} style={{ width: `${(p.kcal / sum) * 100}%` }} />)}
      </div>
      <div className="grid grid-cols-3 gap-2">
        {parts.map((p) => (
          <div key={p.key} className="flex items-start gap-1.5">
            <span className={cn('mt-1.5 size-2 shrink-0 rounded-full', p.color)} />
            <div className="min-w-0">
              <p className="text-xs text-muted-foreground">{t(`nutrition.keys.${p.key}`)}</p>
              <p className="font-semibold tabular-nums">{round(p.grams)} <span className="text-xs font-normal text-muted-foreground">g</span></p>
              <p className="text-[11px] text-muted-foreground">{t('nutrition.ofCalories', { pct: Math.round((p.kcal / sum) * 100) })}</p>
            </div>
          </div>
        ))}
      </div>
    </div>
  )
}

export function NutritionPanel({
  nutrition, servings, onSave, onReset,
}: {
  nutrition: Nutrition | null
  servings: number | null
  onSave?: (values: Nutrients) => Promise<unknown>
  onReset?: () => Promise<unknown>
}) {
  const { t } = useTranslation()
  const [chosen, setMode] = useState<'serving' | 'total'>('serving')
  const [editing, setEditing] = useState(false)
  const [draft, setDraft] = useState<Record<string, string>>({})
  const display = nutritionDisplay(nutrition)
  // No per-serving tab when the serving count is unknown; whole-recipe values only.
  const mode = display && !display.showPerServing ? 'total' : chosen
  const modes = display?.showPerServing === false ? (['total'] as const) : (['serving', 'total'] as const)
  const hidden = display?.level === 'insufficient'
  const counted = nutrition ? countedShare(nutrition) : null
  const values = nutrition ? (mode === 'serving' ? nutrition.per_serving : nutrition.total) : {}
  const looked = (n: Nutrition) => n.breakdown.filter((b) => b.source === 'estimate').map((b) => b.food)

  const openEdit = () => {
    // Values that are not shown (too little counted, servings unknown) are not offered to be pinned as manual.
    const prefill = display?.showPerServing ? nutrition?.per_serving : undefined
    setDraft(Object.fromEntries(NUTRIENT_KEYS.map((k) => [k, prefill?.[k] !== undefined ? String(prefill[k]) : ''])))
    setEditing(true)
  }

  return (
    <div className="grid gap-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="inline-flex rounded-lg border p-0.5 text-xs">
          {modes.map((m) => (
            <button key={m} type="button" onClick={() => setMode(m)} className={cn('rounded-md px-2 py-0.5', mode === m ? 'bg-muted font-medium' : 'text-muted-foreground')}>
              {m === 'serving' ? t('nutrition.perServing') : display?.servingsMissing ? t('nutrition.wholeRecipe') : t('nutrition.total', { count: servings ?? 0 })}
            </button>
          ))}
        </div>
        <div className="no-print flex items-center gap-1">
          {onSave && <Button size="icon-xs" variant="ghost" onClick={openEdit} aria-label={t('nutrition.edit')}><Pencil /></Button>}
          {onReset && nutrition?.source === 'manual' && (
            <Button size="icon-xs" variant="ghost" onClick={() => void onReset()} aria-label={t('nutrition.recalculate')}><RotateCcw /></Button>
          )}
        </div>
      </div>
      {nutrition && display ? (
        <>
          {display.level === 'incomplete' && (
            <Badge variant="outline" className="w-fit border-amber-500">{t('nutrition.incomplete')}</Badge>
          )}
          {hidden ? (
            <p className="text-sm text-muted-foreground">{t('nutrition.notEnough')}</p>
          ) : (
            <>
              <MacroSplit values={values} />
              <dl className="grid grid-cols-2 gap-x-4 gap-y-1.5 text-sm sm:grid-cols-4">
                {NUTRIENT_KEYS.filter((k) => !(hasSplit(values) && MACROS.some((m) => m.key === k))).map((k) => (
                  <div key={k} className={cn('flex flex-col', k === 'calories' && 'col-span-2 sm:col-span-1')}>
                    <dt className="text-xs text-muted-foreground">{t(`nutrition.keys.${k}`)}</dt>
                    <dd className={cn('tabular-nums', k === 'calories' && 'text-lg font-semibold')}>
                      {round(values[k])} <span className="text-xs text-muted-foreground">{UNITS[k]}</span>
                    </dd>
                  </div>
                ))}
              </dl>
            </>
          )}
          {display.servingsMissing && <p className="text-xs text-muted-foreground">{t('nutrition.servingsMissing')}</p>}
          <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
            {counted && (
              <Badge variant={display.level === 'full' ? 'secondary' : 'outline'}>
                {counted.kind === 'percent'
                  ? t('nutrition.countedShare', { pct: counted.pct })
                  : t('nutrition.countedLines', { matched: counted.matched, usable: counted.usable })}
              </Badge>
            )}
            <span>{t(`nutrition.sources.${nutrition.source}`)}</span>
          </div>
          {display.uncounted.length > 0 && (
            <p className="text-xs text-muted-foreground">
              {t('nutrition.unmatched')}: <span dir="auto">{display.uncounted.join(', ')}</span>
            </p>
          )}
          {nutrition.source === 'auto' && !hidden && looked(nutrition).length > 0 && (
            <p className="text-xs text-muted-foreground">
              <span className="me-1 rounded border px-1 py-px">{t('nutrition.estimatedTag')}</span>
              <span dir="auto">{looked(nutrition).join(', ')}</span>
            </p>
          )}
        </>
      ) : (
        <p className="text-sm text-muted-foreground">{t('nutrition.none')}</p>
      )}
      <Dialog open={editing} onOpenChange={setEditing}>
        <DialogContent>
          <DialogHeader><DialogTitle>{t('nutrition.editTitle')}</DialogTitle></DialogHeader>
          <div className="grid grid-cols-2 gap-3">
            {NUTRIENT_KEYS.map((k) => (
              <div key={k} className="grid gap-1">
                <Label htmlFor={`n-${k}`}>{t(`nutrition.keys.${k}`)} ({UNITS[k]})</Label>
                <Input id={`n-${k}`} inputMode="decimal" value={draft[k] ?? ''} onChange={(e) => setDraft((d) => ({ ...d, [k]: e.target.value }))} />
              </div>
            ))}
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setEditing(false)}>{t('common.cancel')}</Button>
            <Button
              onClick={async () => {
                const out: Nutrients = {}
                for (const k of NUTRIENT_KEYS) {
                  const n = Number((draft[k] ?? '').replace(',', '.'))
                  if (draft[k] && Number.isFinite(n) && n >= 0) out[k] = n
                }
                await onSave?.(out)
                setEditing(false)
              }}
            >
              {t('common.save')}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  )
}
