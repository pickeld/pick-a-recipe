import { useCallback, useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { toast } from 'sonner'
import { BellIcon } from 'lucide-react'

import { ApiError } from '@/lib/api'
import {
  currentSubscription,
  disablePush,
  enablePush,
  isPushSupported,
  permissionState,
} from '@/lib/push'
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
 * In the app, its WebViews run no service worker, so the app's own push (bridge
 * level 3) takes over; an older app shows nothing.
 */
export function NotificationsCard() {
  if (!isNativeApp()) return <BrowserNotificationsCard />
  return platform.push.isAvailable() ? <AppNotificationsCard /> : null
}

/** The app owns this device's subscription; the state comes from the app, never from web push. */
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

/**
 * Subscriptions are per browser, not per account, so the state here is read
 * from the PushManager rather than the server: signing in elsewhere should not
 * make this device claim it is subscribed.
 */
function BrowserNotificationsCard() {
  const { t, i18n } = useTranslation()
  const supported = isPushSupported()

  const [subscribed, setSubscribed] = useState(false)
  const [busy, setBusy] = useState(false)
  const [loading, setLoading] = useState(supported)

  const refresh = useCallback(async () => {
    try {
      setSubscribed((await currentSubscription()) !== null)
    } catch {
      setSubscribed(false)
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    if (!supported) return
    void refresh()
  }, [supported, refresh])

  async function handleToggle(next: boolean) {
    setBusy(true)
    try {
      if (next) {
        await enablePush(i18n.language)
        toast.success(t('notifications.browser.on'))
      } else {
        await disablePush()
        toast.success(t('notifications.browser.off'))
      }
      await refresh()
    } catch (err) {
      if (err instanceof ApiError && SUBSCRIBE_ERRORS.has(err.message)) {
        toast.error(t(`notifications.errors.${err.message}`))
      } else {
        toast.error(err instanceof Error ? err.message : t('notifications.browser.failed'))
      }
      // Re-read rather than assuming the toggle failed cleanly: permission may
      // have been granted even though registering the endpoint did not finish.
      await refresh()
    } finally {
      setBusy(false)
    }
  }

  const blocked = permissionState() === 'denied'

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <BellIcon className="size-4" />
          {t('notifications.app.title')}
        </CardTitle>
        <CardDescription>{t('notifications.browser.description')}</CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-3">
        <div className="flex items-center justify-between gap-4 max-w-md">
          <Label htmlFor="push-toggle" className="font-normal">
            {t('notifications.browser.toggle')}
          </Label>
          <Switch
            id="push-toggle"
            // aria-label: see the app switch above.
            aria-label={t('notifications.browser.toggle')}
            checked={subscribed}
            disabled={!supported || blocked || busy || loading}
            onCheckedChange={handleToggle}
          />
        </div>

        {!supported && (
          <p className="text-xs text-muted-foreground">{t('notifications.browser.unsupported')}</p>
        )}

        {supported && blocked && (
          <p className="text-xs text-destructive">{t('notifications.browser.blocked')}</p>
        )}

        {supported && !blocked && (
          <p className="text-xs text-muted-foreground">{t('notifications.browser.scope')}</p>
        )}
      </CardContent>
    </Card>
  )
}
