import { useEffect, useState } from 'react'

import { isPageVisible, platform, subscribePageVisibility } from '@/lib/platform'

/**
 * Keep the screen on while a recipe is open (its page and cook mode): released while hidden, re-acquired when the screen comes back.
 * `unavailable` while nothing can keep it on: no wake lock here (a browser on plain HTTP) or a refused lease.
 */
export function useWakeLock(): { supported: boolean; active: boolean; unavailable: boolean; toggle: () => void } {
  const [supported] = useState(platform.wakeLock.isSupported)
  const [wanted, setWanted] = useState(supported)
  const [active, setActive] = useState(false)
  const [failed, setFailed] = useState(false)

  useEffect(() => {
    if (!supported || !wanted) return
    let release: (() => Promise<void>) | null = null
    // Bumped by every acquire and drop, so an acquire that resolves late releases its own lease.
    let attempt = 0
    const drop = () => {
      attempt += 1
      const held = release
      release = null
      setActive(false)
      if (held) void held()
    }
    const acquire = async () => {
      if (release || !isPageVisible()) return
      const mine = ++attempt
      try {
        const held = await platform.wakeLock.acquire(() => {
          if (release === held) drop()
        })
        if (mine !== attempt || !isPageVisible()) return void held()
        release = held
        setActive(true)
        setFailed(false)
      } catch {
        if (mine !== attempt) return
        setActive(false)
        setFailed(true)
      }
    }
    const onVisibility = () => (isPageVisible() ? void acquire() : drop())
    void acquire()
    const offVisibility = subscribePageVisibility(onVisibility)
    return () => {
      offVisibility()
      drop()
    }
  }, [supported, wanted])

  return { supported, active, unavailable: !supported || (wanted && failed), toggle: () => setWanted((w) => !w) }
}
