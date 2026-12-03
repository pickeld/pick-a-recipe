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

/** Error codes /api/push/subscribe returns, each with a translated message. */
const SUBSCRIBE_ERRORS = new Set([
  'invalid_subscription',
  'push_endpoint_not_allowed',
  'push_endpoint_taken',
  'push_store_failed',
])

/**
 * Per-browser notification opt-in. Shown to every user, admin or not — this is
 * a personal preference, not instance configuration.
 *
 * Hidden in the native app: its WebViews run no service worker, so web push
 * cannot work there, and native push is not built yet.
 */
export function NotificationsCard() {
  return isNativeApp() ? null : <BrowserNotificationsCard />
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
        toast.success('Notifications on for this browser')
      } else {
        await disablePush()
        toast.success('Notifications off for this browser')
      }
      await refresh()
    } catch (err) {
      if (err instanceof ApiError && SUBSCRIBE_ERRORS.has(err.message)) {
        toast.error(t(`notifications.errors.${err.message}`))
      } else {
        toast.error(err instanceof Error ? err.message : 'Could not change notifications')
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
          Notifications
        </CardTitle>
        <CardDescription>
          Get told when a recipe finishes, fails, or is waiting for your approval —
          even with the app closed. Approvals expire, so this is the one worth having.
        </CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-3">
        <div className="flex items-center justify-between gap-4 max-w-md">
          <Label htmlFor="push-toggle" className="font-normal">
            Notify this browser
          </Label>
          <Switch
            id="push-toggle"
            checked={subscribed}
            disabled={!supported || blocked || busy || loading}
            onCheckedChange={handleToggle}
          />
        </div>

        {!supported && (
          <p className="text-xs text-muted-foreground">
            This browser does not support web notifications. On iOS, add the app to your
            Home Screen first.
          </p>
        )}

        {supported && blocked && (
          <p className="text-xs text-destructive">
            Notifications are blocked for this site. Re-allow them in your browser’s site
            settings, then reload.
          </p>
        )}

        {supported && !blocked && (
          <p className="text-xs text-muted-foreground">
            Applies to this browser only — turn it on wherever you want to be notified.
          </p>
        )}
      </CardContent>
    </Card>
  )
}
