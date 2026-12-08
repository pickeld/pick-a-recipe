import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Plus } from 'lucide-react'

import { AppLink } from '@/components/app-link'
import { tagTone } from '@/lib/tag-color'
import { cn } from '@/lib/utils'

const PILL = 'inline-flex h-6 items-center rounded-full px-2.5 text-xs font-medium transition-colors'

/** The "+" that turns into a one-line field: Enter adds the tag, Escape or an empty blur closes it. */
function AddTag({ onAdd, busy }: { onAdd: (name: string) => void; busy?: boolean }) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  const [name, setName] = useState('')

  const close = () => {
    setOpen(false)
    setName('')
  }
  const commit = () => {
    const clean = name.replace(/\s+/g, ' ').trim()
    if (clean) onAdd(clean)
    close()
  }

  if (!open) {
    return (
      <button
        type="button"
        onClick={() => setOpen(true)}
        disabled={busy}
        aria-label={t('recipe.addTag')}
        title={t('recipe.addTag')}
        className={cn(PILL, 'no-print w-6 justify-center border border-dashed border-muted-foreground/50 px-0 text-muted-foreground hover:border-primary hover:text-primary disabled:opacity-50')}
      >
        <Plus className="size-3.5" />
      </button>
    )
  }
  return (
    <input
      autoFocus
      value={name}
      maxLength={60}
      onChange={(e) => setName(e.target.value)}
      onBlur={commit}
      onKeyDown={(e) => {
        if (e.key === 'Enter') {
          e.preventDefault()
          commit()
        } else if (e.key === 'Escape') {
          e.preventDefault()
          close()
        }
      }}
      aria-label={t('recipe.newTag')}
      placeholder={t('recipe.newTag')}
      dir="auto"
      className="no-print h-6 w-32 rounded-full border border-primary bg-background px-2.5 text-xs outline-none"
    />
  )
}

/**
 * A recipe's tags as coloured pills. A pill opens the library filtered to that tag, so it lists the other
 * recipes that have it; the "+" at the end adds a tag to this recipe.
 */
export function TagPills({ tags, dir, busy, onAdd }: {
  tags: string[]
  dir?: 'rtl' | 'ltr'
  busy?: boolean
  onAdd: (name: string) => void
}) {
  const { t } = useTranslation()
  return (
    <div className="flex flex-wrap items-center gap-1.5" dir={dir} data-testid="tag-pills">
      {tags.map((tag) => (
        <AppLink
          key={tag}
          to={`/library?tag=${encodeURIComponent(tag)}`}
          title={t('recipe.moreWithTag', { tag })}
          className={cn(PILL, tagTone(tag))}
        >
          {tag}
        </AppLink>
      ))}
      <AddTag onAdd={onAdd} busy={busy} />
    </div>
  )
}
