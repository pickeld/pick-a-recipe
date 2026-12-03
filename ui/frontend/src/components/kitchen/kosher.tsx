import { useTranslation } from 'react-i18next'

import { KOSHER_USER_VALUES, type KosherInfo, type KosherUserValue, type KosherValue } from '@/lib/kosher'
import { cn } from '@/lib/utils'
import { NativeSelect } from '@/components/ui/native-select'

const TONES: Record<KosherValue, string> = {
  meat: 'bg-rose-100 text-rose-800 dark:bg-rose-950 dark:text-rose-200',
  dairy: 'bg-sky-100 text-sky-800 dark:bg-sky-950 dark:text-sky-200',
  parve: 'bg-emerald-100 text-emerald-800 dark:bg-emerald-950 dark:text-emerald-200',
  mixed: 'bg-amber-100 text-amber-900 dark:bg-amber-950 dark:text-amber-200',
  unknown: 'bg-muted text-muted-foreground',
}

/** "Meat (suggested)" or "Meat (set manually)". */
function useKosherLabel() {
  const { t } = useTranslation()
  return (info: KosherInfo) => {
    const value = t(`kosher.values.${info.value}`)
    return info.source === 'user' ? t('kosher.manual', { value }) : t('kosher.suggested', { value })
  }
}

/** The category as a pill. Cards skip "unknown", which would only add noise there. */
export function KosherBadge({ info, hideUnknown, className }: { info: KosherInfo | undefined; hideUnknown?: boolean; className?: string }) {
  const { t } = useTranslation()
  const label = useKosherLabel()
  if (!info || (hideUnknown && info.value === 'unknown')) return null
  return (
    <span
      className={cn('inline-flex items-center rounded-full px-2 py-0.5 text-xs font-medium', TONES[info.value], className)}
      title={info.source === 'user' ? undefined : t('kosher.hint')}
    >
      {label(info)}
    </span>
  )
}

/** Recipe page: the badge, why it was suggested, and a picker to correct it. */
export function KosherPanel({ info, busy, onChange }: {
  info: KosherInfo
  busy?: boolean
  onChange: (value: KosherUserValue | null) => void
}) {
  const { t } = useTranslation()
  const because = info.because
  const reasons = info.source === 'suggested' && because
    ? (['meat', 'dairy', 'unknown'] as const).filter((k) => because[k].length)
      .map((k) => t(`kosher.because.${k}`, { foods: because[k].slice(0, 4).join(', ') }))
    : []
  return (
    <div className="flex flex-wrap items-center gap-2 text-sm">
      <KosherBadge info={info} />
      <NativeSelect
        value={info.source === 'user' ? info.value : 'auto'}
        onValueChange={(v) => onChange(v === 'auto' ? null : (v as KosherUserValue))}
        size="sm"
        className="no-print w-56"
        aria-label={t('kosher.correct')}
        disabled={busy}
        options={[
          { value: 'auto', label: t('kosher.useSuggestion', { value: t(`kosher.values.${info.suggested}`) }) },
          ...KOSHER_USER_VALUES.map((v) => ({ value: v, label: t(`kosher.values.${v}`) })),
        ]}
      />
      {info.source === 'suggested' && (
        <p className="w-full text-xs text-muted-foreground">
          {[t('kosher.hint'), ...reasons].join(' ')}
        </p>
      )}
    </div>
  )
}
