import { useCallback, useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { toast } from 'sonner'
import { BellIcon } from 'lucide-react'

import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from '@/components/ui/card'
import { Label } from '@/components/ui/label'
import { Switch } from '@/components/ui/switch'
import { isNativeApp } from '@/lib/native/app-mode'
import { AppPushError, platform, type AppPushStatus } from '@/lib/platform'

/** Error codes /api/push/subscribe returns, each with a translated message. */
const SUBSCRIBE_ERRORS = new Set([
  'invalid_subscription',
  'push_endpoint_not_allowed',
  'push_endpoint_taken',
  'push_store_failed',
])

/** Codes a refused `push.enable` or `push.disable` carries, each with a translated message. */
const APP_ERRORS = new Set([...SUBSCRIBE_ERRORS, 'permission_denied', 'push_unavailable', 'network', 'failed'])

/**
 * Per-device notification opt-in. Shown to every user, admin or not — this is
 * a personal preference, not instance configuration.
 *
 * Only the app sends notifications (bridge level 3): a browser gets none, and
 * an older app shows nothing.
 */
export function NotificationsCard() {
  return isNativeApp() && platform.push.isAvailable() ? <AppNotificationsCard /> : null
}

/** The app owns this device's subscription; the state comes from the app. */
function AppNotificationsCard() {
  const { t, i18n } = useTranslation()
  const [status, setStatus] = useState<AppPushStatus | null>(null)
  const [busy, setBusy] = useState(false)

  const refresh = useCallback(async () => setStatus(await platform.push.status()), [])

  useEffect(() => {
    let live = true
    void platform.push.status().then((next) => live && setStatus(next))
    return () => {
      live = false
    }
  }, [])

  async function handleToggle(next: boolean) {
    setBusy(true)
    try {
      if (next) await platform.push.enable(i18n.language)
      else await platform.push.disable()
      toast.success(t(next ? 'notifications.app.on' : 'notifications.app.off'))
    } catch (err) {
      const code = err instanceof AppPushError && APP_ERRORS.has(err.code) ? err.code : 'failed'
      toast.error(t(`notifications.app.errors.${code}`))
    } finally {
      // Re-read either way: a refused change may still have changed the permission.
      await refresh()
      setBusy(false)
    }
  }

  const supported = status?.supported === true
  const blocked = status?.permission === 'denied'

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <BellIcon className="size-4" />
          {t('notifications.app.title')}
        </CardTitle>
        <CardDescription>{t('notifications.app.description')}</CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-3">
        <div className="flex items-center justify-between gap-4 max-w-md">
          <Label htmlFor="app-push-toggle" className="font-normal">
            {t('notifications.app.toggle')}
          </Label>
          <Switch
            id="app-push-toggle"
            // aria-label, not the <label> alone or aria-labelledby: Android WebView 151+ puts a name from a
            // label element where TalkBack 16 doesn't read it, and the switch spoke only "Off, Switch".
            aria-label={t('notifications.app.toggle')}
            checked={status?.enabled === true}
            // Turning off stays possible even when the server stopped offering push.
            disabled={status === null || busy || (!status.enabled && (!supported || blocked))}
            onCheckedChange={handleToggle}
          />
        </div>
        {status !== null && (
          <p className={blocked && supported ? 'text-xs text-destructive' : 'text-xs text-muted-foreground'}>
            {!supported ? t('notifications.app.unsupported') : blocked ? t('notifications.app.blocked') : t('notifications.app.scope')}
          </p>
        )}
      </CardContent>
    </Card>
  )
}
