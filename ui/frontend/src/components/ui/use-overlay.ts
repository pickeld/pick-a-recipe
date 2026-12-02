import { useCallback, useLayoutEffect, useRef, useState } from 'react'

import { isNativeApp } from '@/lib/native/app-mode'
import { pushOverlay } from '@/lib/native/overlay-stack'

type OverlayRootProps = { open?: boolean; defaultOpen?: boolean; onOpenChange?: (open: boolean) => void }

/** Keeps an open overlay on the native back stack, in opening order, until it closes. */
export function useOverlay(open: boolean, close: () => void, transient = false): void {
  const latest = useRef(close)
  useLayoutEffect(() => {
    latest.current = close
  })
  useLayoutEffect(() => {
    if (!open || !isNativeApp()) return
    return pushOverlay(() => latest.current(), { transient })
  }, [open, transient])
}

/** Controlled props for a Radix root that honour the caller's open, defaultOpen and onOpenChange. */
export function useOverlayRoot({ open, defaultOpen, onOpenChange }: OverlayRootProps, transient = false) {
  const [uncontrolled, setUncontrolled] = useState(defaultOpen ?? false)
  const controlled = open !== undefined
  const handleOpenChange = useCallback(
    (next: boolean) => {
      if (!controlled) setUncontrolled(next)
      onOpenChange?.(next)
    },
    [controlled, onOpenChange],
  )
  const isOpen = controlled ? open : uncontrolled
  useOverlay(isOpen, () => handleOpenChange(false), transient)
  return { open: isOpen, onOpenChange: handleOpenChange }
}
