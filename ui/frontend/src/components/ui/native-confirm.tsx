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

type Shown = ConfirmRequest & { action?: () => Promise<unknown>; resolve: (confirmed: boolean) => void }

/**
 * `confirm()` resolves true once the user confirms (and `action` succeeded, in the web dialog). An app at
 * bridge 2 shows its own dialog; otherwise the AlertDialog in `dialog` does, so render it. A newer call
 * answers an open web dialog with false. A call whose component unmounted resolves false, even when a
 * native reply confirms it later, and does not run its action.
 */
export function useNativeConfirm(): [(options: ConfirmOptions) => Promise<boolean>, ReactNode] {
  const { t } = useTranslation()
  // Kept after closing, so the text does not change while the dialog animates out.
  const [shown, setShown] = useState<Shown | null>(null)
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  // The open web dialog. Each call settles only its own promise, so an action still running for an
  // earlier dialog can never answer a later one.
  const current = useRef<Shown | null>(null)
  const mounted = useRef(true)

  const settle = useCallback((entry: Shown, confirmed: boolean) => {
    entry.resolve(confirmed)
    if (current.current !== entry) return
    current.current = null
    setOpen(false)
  }, [])

  useEffect(() => {
    mounted.current = true
    return () => {
      mounted.current = false
      current.current?.resolve(false)
      current.current = null
    }
  }, [])

  const confirm = useCallback(
    async ({ action, ...options }: ConfirmOptions) => {
      const request: ConfirmRequest = { ...options, cancelLabel: options.cancelLabel ?? t('common.cancel'), destructive: options.destructive ?? false }
      const native = await nativeConfirm(request)
      if (native !== undefined) {
        // A late reply for a screen that is gone: what the user confirmed there no longer applies.
        if (!mounted.current) return false
        if (native && request.destructive) void platform.haptic.play('heavy')
        if (native) await action?.().catch(() => undefined)
        return native
      }
      if (!mounted.current) return false
      return new Promise<boolean>((resolve) => {
        if (current.current) settle(current.current, false)
        const entry: Shown = { ...request, action, resolve }
        current.current = entry
        setShown(entry)
        setBusy(false)
        setOpen(true)
      })
    },
    [settle, t],
  )

  const accept = async () => {
    const entry = current.current
    if (!entry) return
    if (entry.destructive) void platform.haptic.play('heavy')
    if (!entry.action) return settle(entry, true)
    setBusy(true)
    try {
      await entry.action()
      settle(entry, true)
    } catch {
      // Stays open: the action reports its own error, and the user may retry.
    } finally {
      if (current.current === entry || current.current === null) setBusy(false)
    }
  }

  const dialog = (
    <AlertDialog open={open} onOpenChange={(next) => !next && !busy && current.current && settle(current.current, false)}>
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
