import { useState, type ReactElement, type ReactNode } from 'react'
import { Slot } from 'radix-ui'

import {
  DropdownMenu,
  DropdownMenuCheckboxItem,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuSub,
  DropdownMenuSubContent,
  DropdownMenuSubTrigger,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { hasNativeChrome, nativeMenu } from '@/lib/native/chrome'

export type MenuItem = {
  label: string
  /** Web only; the app's menu shows labels. */
  icon?: ReactNode
  onSelect?: () => void
  destructive?: boolean
  disabled?: boolean
  /** A checkable item; with `radio`, one of a single-choice group. */
  checked?: boolean
  radio?: boolean
  /** Web only: the menu stays open after a choice, as a checklist does. */
  keepOpen?: boolean
  /** A submenu. */
  items?: MenuEntry[]
}
/** Falsy entries are skipped, so `condition && {…}` works. */
export type MenuEntry = MenuItem | 'separator' | false | null | undefined

type Item = Omit<MenuItem, 'items'> & { items?: Entry[] }
type Entry = Item | 'separator'

/** Drops falsy entries and leading, trailing and repeated separators. */
function tidy(entries: readonly MenuEntry[]): Entry[] {
  const kept: Entry[] = []
  for (const entry of entries) {
    if (!entry || (entry === 'separator' && (kept.length === 0 || kept.at(-1) === 'separator'))) continue
    if (entry === 'separator') {
      kept.push(entry)
      continue
    }
    const { items, ...item } = entry
    kept.push(items ? { ...item, items: tidy(items) } : item)
  }
  if (kept.at(-1) === 'separator') kept.pop()
  return kept
}

function WebEntries({ entries }: { entries: Entry[] }) {
  return entries.map((entry, index) => {
    if (entry === 'separator') return <DropdownMenuSeparator key={index} />
    const { label, icon, onSelect, destructive, disabled, checked, radio, keepOpen, items } = entry
    if (items) {
      return (
        <DropdownMenuSub key={index}>
          <DropdownMenuSubTrigger disabled={disabled}>{icon}{label}</DropdownMenuSubTrigger>
          <DropdownMenuSubContent className="max-h-80 overflow-y-auto">
            <WebEntries entries={items} />
          </DropdownMenuSubContent>
        </DropdownMenuSub>
      )
    }
    const select = (event: Event) => {
      if (keepOpen) event.preventDefault()
      onSelect?.()
    }
    if (checked !== undefined) {
      return (
        <DropdownMenuCheckboxItem key={index} checked={checked} disabled={disabled} onSelect={select} {...(radio ? { role: 'menuitemradio' } : {})}>
          {icon}{label}
        </DropdownMenuCheckboxItem>
      )
    }
    return (
      <DropdownMenuItem key={index} variant={destructive ? 'destructive' : 'default'} disabled={disabled} onSelect={select}>
        {icon}{label}
      </DropdownMenuItem>
    )
  })
}

type NativeMenuProps = {
  items: readonly MenuEntry[]
  /** The menu's heading. */
  title?: string
  align?: 'start' | 'center' | 'end'
  /** Web only: classes for the menu panel. */
  className?: string
  /** The trigger, usually a Button. */
  children: ReactElement
}

/** The app's own menu at bridge 2; otherwise a Radix DropdownMenu with the same entries. */
export function NativeMenu({ items, title, align, className, children }: NativeMenuProps) {
  const [webOpen, setWebOpen] = useState<boolean | null>(null)
  const entries = tidy(items)
  if (webOpen === null && hasNativeChrome('menu')) {
    const open = async () => {
      const chosen = await nativeMenu(entries, title)
      if (chosen === undefined) setWebOpen(true)
      else chosen?.onSelect?.()
    }
    return <Slot.Root onClick={() => void open()}>{children}</Slot.Root>
  }
  return (
    <DropdownMenu {...(webOpen === null ? {} : { open: webOpen, onOpenChange: setWebOpen })}>
      <DropdownMenuTrigger asChild>{children}</DropdownMenuTrigger>
      <DropdownMenuContent align={align} className={className}>
        {title && <DropdownMenuLabel>{title}</DropdownMenuLabel>}
        <WebEntries entries={entries} />
      </DropdownMenuContent>
    </DropdownMenu>
  )
}
