import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useParams } from 'react-router-dom'
import { useTranslation } from 'react-i18next'
import { CalendarDays, Minus, MoreHorizontal, PartyPopper, Plus, ShoppingCart, Trash2, X } from 'lucide-react'
import { toast } from 'sonner'

import { ApiError } from '@/lib/api'
import { kitchen, type Course, type EventDish } from '@/lib/kitchen'
import { clampGuests, COURSES, groupByCourse, localized, MAX_GUESTS, MIN_GUESTS } from '@/lib/events'
import { parseISODate } from '@/lib/kitchen-format'
import { appNavigate } from '@/lib/native/navigation'
import { AppLink } from '@/components/app-link'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { useNativeConfirm } from '@/components/ui/native-confirm'
import { NativeMenu } from '@/components/ui/native-menu'
import { NativeSelect } from '@/components/ui/native-select'
import { Skeleton } from '@/components/ui/skeleton'
import { EmptyState, PageHeader, RecipeImage, errorText } from '@/components/kitchen/bits'
import { RecipePicker } from '@/components/kitchen/recipe-picker'

const NO_COURSE = 'none'

function GuestStepper({ value, busy, onChange }: { value: number; busy: boolean; onChange: (n: number) => void }) {
  const { t } = useTranslation()
  const [draft, setDraft] = useState(String(value))
  const commit = () => {
    const next = clampGuests(Number(draft))
    setDraft(String(next))
    if (next !== value) onChange(next)
  }
  return (
    <div className="flex items-center gap-1" role="group" aria-label={t('events.guests')}>
      <Button size="icon-sm" variant="outline" disabled={busy || value <= MIN_GUESTS} onClick={() => onChange(clampGuests(value - 1))} aria-label={t('events.fewerGuests')}><Minus /></Button>
      <Input
        aria-label={t('events.guests')}
        type="number"
        inputMode="numeric"
        min={MIN_GUESTS}
        max={MAX_GUESTS}
        value={draft}
        onChange={(e) => setDraft(e.target.value)}
        onBlur={commit}
        onKeyDown={(e) => { if (e.key === 'Enter') commit() }}
        className="h-8 w-16 text-center tabular-nums"
      />
      <Button size="icon-sm" variant="outline" disabled={busy || value >= MAX_GUESTS} onClick={() => onChange(clampGuests(value + 1))} aria-label={t('events.moreGuests')}><Plus /></Button>
    </div>
  )
}

function DishRow({ dish, courses, onCourse, onRemove }: {
  dish: EventDish
  courses: Course[]
  onCourse: (course: Course | null) => void
  onRemove: () => void
}) {
  const { t } = useTranslation()
  return (
    <li className="grid gap-2 rounded-lg border p-2" data-testid="event-dish">
      <div className="flex items-center gap-3">
        <RecipeImage src={dish.image_url} alt="" seed={dish.name} className="size-12 shrink-0 rounded-md" />
        <div className="min-w-0 flex-1">
          <AppLink to={`/library/${dish.recipe_id}`} className="block truncate font-medium hover:underline" dir="auto">{dish.name}</AppLink>
          <p className="text-xs text-muted-foreground">
            {dish.scaled ? t('events.scaledFor', { count: dish.servings ?? 0, base: dish.base_servings ?? 0 }) : t('events.notScaled')}
          </p>
        </div>
        <Button size="icon-xs" variant="ghost" onClick={onRemove} aria-label={t('events.removeDish', { name: dish.name })}><X /></Button>
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <NativeSelect
          size="sm"
          className="w-40"
          aria-label={t('events.course')}
          value={dish.course ?? NO_COURSE}
          onValueChange={(v) => onCourse(v === NO_COURSE ? null : (v as Course))}
          options={[
            { value: NO_COURSE, label: t('events.noCourse') },
            ...COURSES.filter((c) => courses.includes(c) || c === dish.course).map((c) => ({ value: c, label: t(`events.courses.${c}`) })),
          ]}
        />
        {dish.ingredients.length > 0 && (
          <details className="w-full text-sm">
            <summary className="cursor-pointer text-muted-foreground">{t('events.showIngredients')}</summary>
            <ul className="mt-1 grid gap-0.5 ps-4">
              {dish.ingredients.map((i, n) => (
                <li key={n} dir="auto">
                  <span className="tabular-nums">{[i.display_quantity, i.display_unit].filter(Boolean).join(' ')}</span> {i.food}
                  {i.notes && <span className="text-muted-foreground">, {i.notes}</span>}
                </li>
              ))}
            </ul>
          </details>
        )}
      </div>
    </li>
  )
}

export function EventPage() {
  const { eventId } = useParams()
  const id = Number(eventId)
  const { t, i18n } = useTranslation()
  const qc = useQueryClient()
  const key = ['kitchen', 'events', 'detail', id]
  const { data: event, error, isLoading } = useQuery({
    queryKey: key,
    queryFn: () => kitchen.event(id),
    enabled: Number.isInteger(id) && id > 0,
    retry: (count, err) => !(err instanceof ApiError && err.status === 404) && count < 2,
  })
  const [picker, setPicker] = useState<{ course: Course | null } | null>(null)
  const [confirm, confirmDialog] = useNativeConfirm()

  const refresh = () => qc.invalidateQueries({ queryKey: ['kitchen', 'events'] })
  const update = useMutation({
    mutationFn: (patch: Parameters<typeof kitchen.updateEvent>[1]) => kitchen.updateEvent(id, patch),
    onSuccess: (next) => {
      qc.setQueryData(key, next)
      void qc.invalidateQueries({ queryKey: ['kitchen', 'events', 'list'] })
    },
    onError: (err) => toast.error(errorText(err)),
  })
  const run = async (action: () => Promise<unknown>) => {
    try {
      await action()
      await refresh()
    } catch (err) {
      toast.error(errorText(err))
    }
  }

  if (!Number.isInteger(id) || id <= 0 || (error instanceof ApiError && error.status === 404)) {
    return (
      <div className="mx-auto max-w-3xl">
        <EmptyState icon={<PartyPopper />} title={t('events.notFound')}>
          <AppLink to="/events" className="underline">{t('events.allEvents')}</AppLink>
        </EmptyState>
      </div>
    )
  }
  if (isLoading || !event) return <div className="mx-auto grid max-w-3xl gap-3"><Skeleton className="h-10" /><Skeleton className="h-40" /></div>

  const groups = groupByCourse(event.courses, event.dishes)
  const missing = COURSES.filter((c) => !event.courses.includes(c))
  const dateText = parseISODate(event.date).toLocaleDateString(i18n.language === 'he' ? 'he-IL' : 'en-GB', { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' })

  const toShopping = () => run(async () => {
    const res = await kitchen.eventToShopping(id)
    void qc.invalidateQueries({ queryKey: ['kitchen', 'shopping'] })
    toast.success(t('events.addedToShopping', { count: res.added }), {
      action: { label: t('nav.shopping'), onClick: () => appNavigate('/shopping') },
    })
  })
  const remove = async () => {
    const yes = await confirm({ title: t('events.deleteTitle', { name: event.name }), message: t('events.deleteBody'), confirmLabel: t('events.delete'), destructive: true })
    if (!yes) return
    try {
      await kitchen.deleteEvent(id)
      void qc.invalidateQueries({ queryKey: ['kitchen', 'events', 'list'] })
      toast.success(t('events.deleted'))
      appNavigate('/events', { replace: true })
    } catch (err) {
      toast.error(errorText(err))
    }
  }

  return (
    <div className="mx-auto grid max-w-3xl gap-4">
      <PageHeader
        title={event.name}
        actions={
          <>
            <Button size="sm" variant="outline" disabled={!event.dishes.length} onClick={() => void toShopping()}><ShoppingCart className="size-4" />{t('events.toShopping')}</Button>
            <NativeMenu align="end" items={[{ label: t('events.delete'), icon: <Trash2 />, destructive: true, onSelect: () => void remove() }]}>
              <Button variant="outline" size="icon-sm" aria-label={t('common.more')}><MoreHorizontal /></Button>
            </NativeMenu>
          </>
        }
      />
      <div className="flex flex-wrap items-center justify-between gap-3">
        <span className="inline-flex items-center gap-1.5 text-sm text-muted-foreground"><CalendarDays className="size-4" />{dateText}</span>
        <GuestStepper key={event.guests} value={event.guests} busy={update.isPending} onChange={(guests) => update.mutate({ guests })} />
      </div>
      {event.preset_info?.note && (
        <p className="rounded-lg border px-3 py-2 text-sm" data-testid="preset-note">{localized(event.preset_info.note, i18n.language)}</p>
      )}

      {!groups.length && <p className="text-sm text-muted-foreground">{t('events.emptyMenu')}</p>}
      {groups.map((group) => {
        const label = group.course ? t(`events.courses.${group.course}`) : t('events.noCourse')
        return (
          <Card key={group.course ?? NO_COURSE} className="gap-3" data-testid={`course-${group.course ?? NO_COURSE}`}>
            <CardHeader className="flex flex-row items-center justify-between gap-2">
              <CardTitle className="text-base">{label}</CardTitle>
              <Button size="sm" variant="ghost" onClick={() => setPicker({ course: group.course })} aria-label={t('events.addDishTo', { course: label })}>
                <Plus className="size-4" />{t('events.addDish')}
              </Button>
            </CardHeader>
            <CardContent>
              {group.dishes.length ? (
                <ul className="grid gap-2">
                  {group.dishes.map((dish) => (
                    <DishRow
                      key={dish.id}
                      dish={dish}
                      courses={event.courses}
                      onCourse={(course) => void run(() => kitchen.updateEventDish(id, dish.id, { course }))}
                      onRemove={() => void run(() => kitchen.removeEventDish(id, dish.id))}
                    />
                  ))}
                </ul>
              ) : <p className="text-sm text-muted-foreground">{t('events.emptyCourse')}</p>}
            </CardContent>
          </Card>
        )
      })}

      <div className="flex flex-wrap items-center gap-2">
        {missing.length > 0 && (
          <NativeSelect
            size="sm"
            className="w-48"
            aria-label={t('events.addCourse')}
            placeholder={t('events.addCourse')}
            value={undefined}
            onValueChange={(c) => update.mutate({ courses: [...event.courses, c as Course] })}
            options={missing.map((c) => ({ value: c, label: t(`events.courses.${c}`) }))}
          />
        )}
        {!event.courses.length && (
          <Button size="sm" variant="outline" onClick={() => setPicker({ course: null })}><Plus className="size-4" />{t('events.addDish')}</Button>
        )}
      </div>

      <RecipePicker
        open={!!picker}
        onOpenChange={(v) => !v && setPicker(null)}
        title={picker?.course ? t('events.addDishTo', { course: t(`events.courses.${picker.course}`) }) : t('events.addDish')}
        allowText={false}
        showServings={false}
        onPick={(choice) => {
          if (!picker || !('recipe' in choice)) return
          const course = picker.course
          setPicker(null)
          void run(() => kitchen.addEventDish(id, choice.recipe.id, course))
        }}
      />
      {confirmDialog}
    </div>
  )
}
