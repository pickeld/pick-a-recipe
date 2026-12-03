import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import { ChevronDownIcon, LogOutIcon, SmartphoneIcon } from 'lucide-react'

import { api } from '@/lib/api'
import { formatDeviceDate } from '@/lib/devices'
import {
  deviceListKey,
  isMissingDevice,
  listDevices,
  revokeDevice,
  type AdminDevice,
} from '@/lib/devices-api'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from '@/components/ui/card'
import { useNativeConfirm } from '@/components/ui/native-confirm'

type Target = { username: string; device: AdminDevice }

function DeviceRow({ device, onRevoke }: { device: AdminDevice; onRevoke: () => void }) {
  const { t, i18n } = useTranslation()
  const date = (seconds: number) => formatDeviceDate(seconds, i18n.language)

  return (
    <li className="flex flex-wrap items-start gap-3 py-2">
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-center gap-2">
          <span className="truncate font-medium" dir="auto">
            {device.label ?? t('users.devices.unnamed')}
          </span>
          <Badge variant="outline">{t(`users.devices.platform.${device.platform}`)}</Badge>
          {device.current && <Badge variant="secondary">{t('users.devices.current')}</Badge>}
        </div>
        <dl className="mt-1 grid grid-cols-[auto_1fr] gap-x-3 text-xs text-muted-foreground">
          <dt>{t('users.devices.signedIn')}</dt>
          <dd>{date(device.signed_in_at)}</dd>
          <dt>{t('users.devices.lastActive')}</dt>
          <dd>{date(device.last_active_at)}</dd>
          <dt>{t('users.devices.expires')}</dt>
          <dd>{date(device.expires_at)}</dd>
        </dl>
      </div>
      <Button variant="outline" size="sm" onClick={onRevoke}>
        <LogOutIcon />
        {t('users.devices.revoke')}
      </Button>
    </li>
  )
}

function UserDevices({ username, onRevoke }: {
  username: string
  onRevoke: (device: AdminDevice) => void
}) {
  const { t } = useTranslation()
  // gcTime 0: a collapsed account's devices are dropped, not cached.
  const { data, isLoading, isError } = useQuery({
    queryKey: deviceListKey(username),
    queryFn: () => listDevices(username),
    gcTime: 0,
  })

  if (isLoading) return <p className="text-sm text-muted-foreground">{t('common.loading')}</p>
  if (isError || !data) return <p className="text-sm text-destructive">{t('users.devices.listError')}</p>
  if (data.devices.length === 0) {
    return <p className="text-sm text-muted-foreground">{t('users.devices.none')}</p>
  }
  return (
    <div className="flex flex-col">
      <p className="text-xs text-muted-foreground">
        {t('users.devices.count', { count: data.devices.length })}
      </p>
      <ul className="divide-y divide-border">
        {data.devices.map(device => (
          <DeviceRow key={device.id} device={device} onRevoke={() => onRevoke(device)} />
        ))}
      </ul>
    </div>
  )
}

/** Admin-only: every account's app sign-ins, in local and SSO mode alike. */
export function DevicesCard() {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const [expanded, setExpanded] = useState<ReadonlySet<string>>(new Set())
  const [confirm, confirmDialog] = useNativeConfirm()

  const { data, isLoading, isError } = useQuery({
    queryKey: ['users'],
    queryFn: api.listUsers,
  })

  const revoke = useMutation({
    mutationFn: ({ username, device }: Target) => revokeDevice(username, device.id),
    onSuccess: async (_, { username }) => {
      toast.success(t('users.devices.revoked'))
      await queryClient.invalidateQueries({ queryKey: deviceListKey(username) })
    },
    onError: async (err: unknown) => {
      if (!isMissingDevice(err)) {
        toast.error(t('users.devices.revokeError'))
        return
      }
      toast.error(t('users.devices.missing'))
      await queryClient.invalidateQueries({ queryKey: ['users'] })
    },
  })

  const toggle = (username: string) => {
    setExpanded(prev => {
      const next = new Set(prev)
      if (!next.delete(username)) next.add(username)
      return next
    })
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <SmartphoneIcon className="size-4" />
          {t('users.devices.title')}
        </CardTitle>
        <CardDescription>{t('users.devices.description')}</CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col">
        {isLoading ? (
          <div className="h-9 w-full animate-pulse rounded-lg bg-muted" />
        ) : isError || !data ? (
          <p className="text-sm text-destructive">{t('users.devices.usersError')}</p>
        ) : (
          data.users.map(user => {
            const open = expanded.has(user.username)
            return (
              <div key={user.username} className="border-b border-border py-2 last:border-b-0">
                <Button
                  variant="ghost"
                  className="w-full justify-between"
                  aria-expanded={open}
                  onClick={() => toggle(user.username)}
                >
                  <span className="truncate" dir="auto">{user.username}</span>
                  <ChevronDownIcon className={open ? 'rotate-180' : undefined} />
                </Button>
                {open && (
                  <div className="px-3 pb-1">
                    <UserDevices
                      username={user.username}
                      onRevoke={device =>
                        void confirm({
                          title: t('users.devices.revokeTitle'),
                          message: t(device.current ? 'users.devices.revokeCurrentBody' : 'users.devices.revokeBody'),
                          confirmLabel: t('users.devices.revoke'),
                          destructive: true,
                          // A failure keeps the web dialog open for a retry; a device already gone closes it.
                          action: () =>
                            revoke.mutateAsync({ username: user.username, device }).catch((err: unknown) => {
                              if (!isMissingDevice(err)) throw err
                            }),
                        })
                      }
                    />
                  </div>
                )}
              </div>
            )
          })
        )}
      </CardContent>

      {confirmDialog}
    </Card>
  )
}
