import { useCallback, useEffect, useState } from 'react'
import { useOfflineScope } from '@/hooks/use-offline-scope'
import { useSession } from '@/hooks/use-session'
import { scopedKey } from '@/lib/offline-cache'
import type { UnitSystem } from '@/lib/kitchen'

// Both live under the signed-in user's offline scope, so another account on this device never reads them and
// they go with that user's offline data. The unscoped legacy `kitchen-units` key has no reliable owner: ignored.
const DEVICE_KEY = 'units:device'
const DEFAULT_KEY = 'units:default'

const asSystem = (v: unknown): UnitSystem | null => (v === 'original' || v === 'metric' || v === 'us' ? v : null)

function read(scope: string | null, name: string): UnitSystem | null {
  if (!scope) return null
  try {
    return asSystem(localStorage.getItem(scopedKey(scope, name)))
  } catch {
    return null // Storage blocked: no remembered choice.
  }
}

function write(scope: string, name: string, value: UnitSystem | null): void {
  try {
    if (value) localStorage.setItem(scopedKey(scope, name), value)
    else localStorage.removeItem(scopedKey(scope, name))
  } catch {
    // Not remembered: the choice holds for this screen only.
  }
}

/** Forget this device's choice for `scope`, so the account's default applies again. */
export function clearUnitOverride(scope: string | null): void {
  if (scope) write(scope, DEVICE_KEY, null)
}

/** Remember the account default the server last confirmed. */
export function rememberUnitDefault(scope: string | null, value: UnitSystem): void {
  if (scope) write(scope, DEFAULT_KEY, value)
}

/**
 * Remembers the account default each time the server confirms it for this user, and returns it. Mounted once in
 * the app shell as well, so the default is cached from any screen, not only after a recipe page was open.
 */
export function useRememberUnitDefault(): UnitSystem | null {
  const { scope, store } = useOfflineScope()
  const session = useSession().data
  const confirmed = session && store && session.user === store.user ? asSystem(session.recipe_units) : null
  useEffect(() => {
    if (confirmed) rememberUnitDefault(scope, confirmed)
  }, [scope, confirmed])
  return confirmed
}

/**
 * The units a recipe is shown in: this account's device override (an explicit `original` counts), else the
 * account default, else `original`. Both are read per render from this account's offline scope, so a default
 * that arrives after the first render still applies, and offline the last confirmed one does.
 */
export function useUnitPreference(): [UnitSystem, (u: UnitSystem) => void] {
  const { scope } = useOfflineScope()
  // Re-renders after a choice; also the screen-only choice when there is no scope to keep it in.
  const [local, setLocal] = useState<{ scope: string | null; value: UnitSystem } | null>(null)
  const [, bump] = useState(0)

  const confirmed = useRememberUnitDefault()

  const choose = useCallback((u: UnitSystem) => {
    if (scope) write(scope, DEVICE_KEY, u)
    setLocal({ scope, value: u })
    bump((n) => n + 1)
  }, [scope])

  const override = read(scope, DEVICE_KEY) ?? (local && local.scope === scope ? local.value : null)
  return [override ?? confirmed ?? read(scope, DEFAULT_KEY) ?? 'original', choose]
}
