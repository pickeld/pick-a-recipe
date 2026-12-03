import { isNativeApp } from './app-mode.ts'
import { NativeBridgeTimeoutError, post, send, supportsComponent } from './bridge.ts'
import type { AlertConfirmPayload, MenuShowPayload, SelectShowPayload, ThemeSetPayload } from './bridge-types.ts'

type Reply = Record<string, unknown>

/** How long a native dialog may wait on the user before the page treats it as dismissed. */
export const USER_CHOICE_TIMEOUT_MS = 10 * 60 * 1000

export type ConfirmRequest = Omit<AlertConfirmPayload, 'message'> & { message?: string }

export type NativeMenuItem = {
  label: string
  destructive?: boolean
  disabled?: boolean
  checked?: boolean
  /** A submenu: choosing the item opens these as a second native menu. */
  items?: NativeMenuEntry[]
}
export type NativeMenuEntry = NativeMenuItem | 'separator'

export type NativeSelectOption = { value: string; label: string; disabled?: boolean }

/** True when the app presents this dialog natively; otherwise the page shows its own. */
export function hasNativeChrome(component: 'alert' | 'menu' | 'select'): boolean {
  return isNativeApp() && supportsComponent(component)
}

/**
 * `undefined` when nothing native was shown, so the caller shows the web dialog. A timeout counts as a
 * dismissal: the app may still be showing its dialog, and a second, web one would stack on top.
 */
async function ask<T>(call: () => Promise<Reply>, read: (reply: Reply) => T, dismissed: T): Promise<T | undefined> {
  try {
    return read(await call())
  } catch (error) {
    return error instanceof NativeBridgeTimeoutError ? dismissed : undefined
  }
}

/** Resolves true only on an explicit confirmation. */
export async function nativeConfirm(request: ConfirmRequest): Promise<boolean | undefined> {
  if (!hasNativeChrome('alert')) return undefined
  const { message, ...rest } = request
  const data: AlertConfirmPayload = message ? { ...rest, message } : rest
  return ask(() => send('alert', 'confirm', data, { timeoutMs: USER_CHOICE_TIMEOUT_MS }), (reply) => reply.confirmed === true, false)
}

function wireItems(entries: readonly NativeMenuEntry[]): MenuShowPayload['items'] {
  const items: MenuShowPayload['items'] = []
  let section = 0
  entries.forEach((entry, index) => {
    if (entry === 'separator') {
      if (items.length > 0 && items.at(-1)?.section === section) section++
      return
    }
    const { label, destructive, disabled, checked } = entry
    items.push({
      id: String(index),
      label,
      section,
      ...(destructive ? { destructive } : {}),
      ...(disabled ? { disabled } : {}),
      ...(checked === undefined ? {} : { checked }),
      ...(entry.items ? { submenu: true } : {}),
    })
  })
  return items
}

/** The chosen item, opening submenus as further menus; null when dismissed. */
export async function nativeMenu<T extends NativeMenuItem>(entries: readonly (T | 'separator')[], title?: string): Promise<T | null | undefined> {
  if (!hasNativeChrome('menu')) return undefined
  const items = wireItems(entries)
  // Nothing to choose from: never post an empty menu. NativeMenu disables its trigger first.
  if (!items.length) return null
  const data: MenuShowPayload = title ? { title, items } : { items }
  const chosen = await ask(
    () => send('menu', 'show', data, { timeoutMs: USER_CHOICE_TIMEOUT_MS }),
    (reply) => items.find((item) => item.id === reply.id && !item.disabled) ?? null,
    null,
  )
  if (!chosen) return chosen
  const entry = entries[Number(chosen.id)] as T
  if (!entry.items) return entry
  // The first menu was shown, so a submenu that cannot open counts as dismissed.
  return ((await nativeMenu(entry.items, entry.label)) as T | null | undefined) ?? null
}

/** The chosen value; null when dismissed. */
export async function nativeSelect(options: readonly NativeSelectOption[], value?: string, title?: string): Promise<string | null | undefined> {
  if (!hasNativeChrome('select')) return undefined
  // Nothing to choose from: never post an empty picker. NativeSelect disables its trigger first.
  if (!options.length) return null
  const data: SelectShowPayload = {
    options: options.map(({ value, label, disabled }) => ({ value, label, ...(disabled ? { disabled } : {}) })),
    ...(value === undefined ? {} : { value }),
    ...(title ? { title } : {}),
  }
  return ask(
    () => send('select', 'show', data, { timeoutMs: USER_CHOICE_TIMEOUT_MS }),
    (reply) => options.find((option) => option.value === reply.value && !option.disabled)?.value ?? null,
    null,
  )
}

/** Tells the app which appearance its own chrome should match. Fire and forget. */
export function reportTheme(appearance: ThemeSetPayload['appearance']): void {
  if (isNativeApp() && supportsComponent('theme')) post('theme', 'set', { appearance })
}
