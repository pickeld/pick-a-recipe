import { useState, type HTMLAttributes, type ReactElement, type ReactNode } from 'react'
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
import { useMounted } from '@/hooks/use-mounted'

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

/** Drops falsy entries, submenus left with no entries, and leading, trailing and repeated separators. */
function tidy(entries: readonly MenuEntry[]): Entry[] {
  const kept: Entry[] = []
  for (const entry of entries) {
    if (!entry || (entry === 'separator' && (kept.length === 0 || kept.at(-1) === 'separator'))) continue
    if (entry === 'separator') {
      kept.push(entry)
      continue
    }
    const { items, ...item } = entry
    if (!items) {
      kept.push(item)
      continue
    }
    const sub = tidy(items)
    if (sub.length) kept.push({ ...item, items: sub })
  }
  // A dropped submenu can leave two separators side by side.
  for (let i = kept.length - 1; i > 0; i--) if (kept[i] === 'separator' && kept[i - 1] === 'separator') kept.splice(i, 1)
  if (kept[0] === 'separator') kept.shift()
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

/**
 * The app's own menu at bridge 2; otherwise a Radix DropdownMenu with the same entries. With no entries
 * left the trigger is disabled, so no empty menu opens.
 */
export function NativeMenu({ items, title, align, className, children }: NativeMenuProps) {
  const [webOpen, setWebOpen] = useState<boolean | null>(null)
  const mounted = useMounted()
  const entries = tidy(items)
  const empty = entries.length === 0
  if (webOpen === null && hasNativeChrome('menu')) {
    const open = async () => {
      const chosen = await nativeMenu(entries, title)
      // A reply for a screen that is gone runs nothing.
      if (!mounted.current) return
      if (chosen === undefined) setWebOpen(true)
      else chosen?.onSelect?.()
    }
    return (
      // Slot passes `disabled` on to the trigger button; its own props type leaves it out. No aria-haspopup or
      // aria-expanded: the menu is a native dialog, and Android WebView turns such a button into a Spinner whose
      // name TalkBack drops ("menu pop up button").
      <Slot.Root {...({ disabled: empty } as HTMLAttributes<HTMLElement>)} onClick={() => void open()}>
        {children}
      </Slot.Root>
    )
  }
  return (
    <DropdownMenu {...(webOpen === null ? {} : { open: webOpen, onOpenChange: setWebOpen })}>
      <DropdownMenuTrigger asChild disabled={empty}>{children}</DropdownMenuTrigger>
      <DropdownMenuContent align={align} className={className}>
        {title && <DropdownMenuLabel>{title}</DropdownMenuLabel>}
        <WebEntries entries={entries} />
      </DropdownMenuContent>
    </DropdownMenu>
  )
}
