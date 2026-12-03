import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'

import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from '@/components/ui/alert-dialog'
import { nativeConfirm, type ConfirmRequest } from '@/lib/native/chrome'
import { platform } from '@/lib/platform'

export type ConfirmOptions = {
  title: string
  message?: string
  confirmLabel: string
  cancelLabel?: string
  destructive?: boolean
  /**
   * Runs after the user confirms. The web dialog stays open with its buttons disabled until it settles,
   * and stays open after a rejection so the user can retry; the app's dialog has already closed.
   */
  action?: () => Promise<unknown>
}

type Shown = ConfirmRequest & { action?: () => Promise<unknown> }

/**
 * `confirm()` resolves true once the user confirms (and `action` succeeded, in the web dialog). An app at
 * bridge 2 shows its own dialog; otherwise the AlertDialog in `dialog` does, so render it.
 */
export function useNativeConfirm(): [(options: ConfirmOptions) => Promise<boolean>, ReactNode] {
  const { t } = useTranslation()
  // Kept after closing, so the text does not change while the dialog animates out.
  const [shown, setShown] = useState<Shown | null>(null)
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const resolver = useRef<((confirmed: boolean) => void) | null>(null)

  const finish = useCallback((confirmed: boolean) => {
    resolver.current?.(confirmed)
    resolver.current = null
    setOpen(false)
  }, [])

  useEffect(() => () => resolver.current?.(false), [])

  const confirm = useCallback(
    async ({ action, ...options }: ConfirmOptions) => {
      const request: ConfirmRequest = { ...options, cancelLabel: options.cancelLabel ?? t('common.cancel'), destructive: options.destructive ?? false }
      const native = await nativeConfirm(request)
      if (native !== undefined) {
        if (native && request.destructive) void platform.haptic.play('heavy')
        if (native) await action?.().catch(() => undefined)
        return native
      }
      return new Promise<boolean>((resolve) => {
        resolver.current?.(false)
        resolver.current = resolve
        setShown({ ...request, action })
        setOpen(true)
      })
    },
    [t],
  )

  const accept = async () => {
    if (shown?.destructive) void platform.haptic.play('heavy')
    if (!shown?.action) return finish(true)
    setBusy(true)
    try {
      await shown.action()
      finish(true)
    } catch {
      // Stays open: the action reports its own error, and the user may retry.
    } finally {
      setBusy(false)
    }
  }

  const dialog = (
    <AlertDialog open={open} onOpenChange={(next) => !next && !busy && finish(false)}>
      <AlertDialogContent {...(shown?.message ? {} : { 'aria-describedby': undefined })}>
        <AlertDialogHeader>
          <AlertDialogTitle>{shown?.title}</AlertDialogTitle>
          {shown?.message && <AlertDialogDescription>{shown.message}</AlertDialogDescription>}
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel disabled={busy}>{shown?.cancelLabel}</AlertDialogCancel>
          <AlertDialogAction
            variant={shown?.destructive ? 'destructive' : 'default'}
            disabled={busy}
            onClick={(event) => {
              event.preventDefault()
              void accept()
            }}
          >
            {shown?.confirmLabel}
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  )

  return [confirm, dialog]
}
