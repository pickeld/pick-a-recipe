import { useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { CalendarDays, PartyPopper, Plus, Users } from 'lucide-react'
import { toast } from 'sonner'

import { kitchen } from '@/lib/kitchen'
import { clampGuests, localized, MAX_GUESTS, MIN_GUESTS } from '@/lib/events'
import { parseISODate, toISODate } from '@/lib/kitchen-format'
import { appNavigate } from '@/lib/native/navigation'
import { AppLink } from '@/components/app-link'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { NativeSelect } from '@/components/ui/native-select'
import { EmptyState, PageHeader, errorText } from '@/components/kitchen/bits'

const BLANK = 'blank'

function CreateEventDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (v: boolean) => void }) {
  const { t, i18n } = useTranslation()
  const qc = useQueryClient()
  const { data } = useQuery({ queryKey: ['kitchen', 'events', 'presets'], queryFn: kitchen.eventPresets, staleTime: Infinity })
  const [preset, setPreset] = useState(BLANK)
  const [name, setName] = useState('')
  const [date, setDate] = useState(() => toISODate(new Date()))
  const [guests, setGuests] = useState('6')
  const [busy, setBusy] = useState(false)

  const chosen = data?.presets.find((p) => p.key === preset)
  const pickPreset = (key: string) => {
    setPreset(key)
    const next = data?.presets.find((p) => p.key === key)
    setName(next ? localized(next.name, i18n.language) : '')
  }

  const create = async () => {
    setBusy(true)
    try {
      const lang = i18n.language.startsWith('he') ? 'he' : 'en'
      const event = await kitchen.createEvent({
        name: name.trim() || undefined, date, guests: clampGuests(Number(guests)),
        preset: chosen ? chosen.key : null, lang,
      })
      void qc.invalidateQueries({ queryKey: ['kitchen', 'events'] })
      onOpenChange(false)
      appNavigate(`/events/${event.id}`)
    } catch (err) {
      toast.error(errorText(err))
    } finally {
      setBusy(false)
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader><DialogTitle>{t('events.createTitle')}</DialogTitle></DialogHeader>
        <div className="grid gap-3">
          <div className="grid gap-1.5">
            <Label htmlFor="event-preset">{t('events.preset')}</Label>
            <NativeSelect
              id="event-preset"
              aria-label={t('events.preset')}
              value={preset}
              onValueChange={pickPreset}
              options={[
                { value: BLANK, label: t('events.blank') },
                ...(data?.presets ?? []).map((p) => ({ value: p.key, label: localized(p.name, i18n.language) })),
              ]}
            />
            {chosen?.note && <p className="text-xs text-muted-foreground" data-testid="preset-note">{localized(chosen.note, i18n.language)}</p>}
          </div>
          <div className="grid gap-1.5">
            <Label htmlFor="event-name">{t('events.name')}</Label>
            <Input id="event-name" value={name} maxLength={120} onChange={(e) => setName(e.target.value)} dir="auto" />
          </div>
          <div className="grid grid-cols-2 gap-3">
            <div className="grid gap-1.5">
              <Label htmlFor="event-date">{t('events.date')}</Label>
              <Input id="event-date" type="date" value={date} onChange={(e) => setDate(e.target.value)} />
            </div>
            <div className="grid gap-1.5">
              <Label htmlFor="event-guests">{t('events.guests')}</Label>
              <Input id="event-guests" type="number" inputMode="numeric" min={MIN_GUESTS} max={MAX_GUESTS} value={guests} onChange={(e) => setGuests(e.target.value)} />
            </div>
          </div>
        </div>
        <DialogFooter>
          <Button disabled={busy || !date || (!name.trim() && !chosen)} onClick={() => void create()}>{t('events.create')}</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

export function EventsPage() {
  const { t, i18n } = useTranslation()
  const [creating, setCreating] = useState(false)
  // A new key each time, so the dialog opens with a fresh form.
  const [opened, setOpened] = useState(0)
  const { data, isLoading } = useQuery({ queryKey: ['kitchen', 'events', 'list'], queryFn: kitchen.events })
  const dateFmt = new Intl.DateTimeFormat(i18n.language === 'he' ? 'he-IL' : 'en-GB', { weekday: 'short', day: 'numeric', month: 'short', year: 'numeric' })

  return (
    <div className="mx-auto grid max-w-3xl gap-4">
      <PageHeader
        title={t('events.title')}
        description={t('events.description')}
        actions={<Button size="sm" onClick={() => { setOpened((n) => n + 1); setCreating(true) }}><Plus className="size-4" />{t('events.new')}</Button>}
      />
      {!isLoading && !data?.events.length ? (
        <EmptyState icon={<PartyPopper />} title={t('events.none')}>{t('events.noneHint')}</EmptyState>
      ) : (
        <ul className="grid gap-2">
          {data?.events.map((e) => (
            <li key={e.id}>
              <AppLink to={`/events/${e.id}`} className="block">
                <Card className="gap-1 p-4 transition-colors hover:bg-muted/50">
                  <p className="font-medium" dir="auto">{e.name}</p>
                  <p className="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm text-muted-foreground">
                    <span className="inline-flex items-center gap-1"><CalendarDays className="size-3.5" />{dateFmt.format(parseISODate(e.date))}</span>
                    <span className="inline-flex items-center gap-1"><Users className="size-3.5" />{t('events.guestCount', { count: e.guests })}</span>
                    <span>{t('events.dishCount', { count: e.dish_count ?? 0 })}</span>
                  </p>
                </Card>
              </AppLink>
            </li>
          ))}
        </ul>
      )}
      <CreateEventDialog key={opened} open={creating} onOpenChange={setCreating} />
    </div>
  )
}
