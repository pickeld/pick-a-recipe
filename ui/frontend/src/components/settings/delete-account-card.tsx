import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useMutation } from '@tanstack/react-query'
import { toast } from 'sonner'
import { UserXIcon } from 'lucide-react'

import { api, ApiError } from '@/lib/api'
import { signOutDocument } from '@/lib/native/navigation'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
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

/**
 * Delete your own account (Google Play's in-app deletion path). Shown to every
 * user. Local accounts confirm with their password; single sign-on accounts
 * type their username, since the server cannot re-check the provider's password.
 */
export function DeleteAccountCard({ username, localAuth }: { username: string; localAuth: boolean }) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  const [confirm, setConfirm] = useState('')

  const remove = useMutation({
    mutationFn: () => api.deleteOwnAccount(localAuth ? { password: confirm } : { username: confirm }),
    // The account is gone; sign out the way the sidebar does, so the app's
    // shell sees /logout and signs out natively.
    onSuccess: () => signOutDocument(),
    // The server's messages are English only; the cases a user can hit get
    // translated text, anything else falls back to the generic failure.
    onError: (err: unknown) => {
      const status = err instanceof ApiError ? err.status : 0
      const key =
        status === 403 ? (localAuth ? 'wrongPassword' : 'wrongUsername')
          : status === 429 ? 'tooManyAttempts'
            : status === 400 ? 'lastAdmin'
              : 'failed'
      toast.error(t(`deleteAccount.${key}`))
    },
  })

  const ready = localAuth ? confirm.length > 0 : confirm === username

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <UserXIcon className="size-4" />
          {t('deleteAccount.title')}
        </CardTitle>
        <CardDescription>{t('deleteAccount.description')}</CardDescription>
      </CardHeader>
      <CardContent>
        <Button variant="destructive" onClick={() => setOpen(true)}>
          {t('deleteAccount.button')}
        </Button>
      </CardContent>

      <AlertDialog
        open={open}
        onOpenChange={next => {
          if (remove.isPending) return
          setOpen(next)
          if (!next) setConfirm('')
        }}
      >
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>{t('deleteAccount.confirmTitle')}</AlertDialogTitle>
            <AlertDialogDescription>
              {t('deleteAccount.confirmBody')}
              {!localAuth && <> {t('deleteAccount.ssoNote')}</>}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="delete-account-confirm">
              {localAuth ? t('deleteAccount.passwordLabel') : t('deleteAccount.usernameLabel', { username })}
            </Label>
            <Input
              id="delete-account-confirm"
              type={localAuth ? 'password' : 'text'}
              autoComplete={localAuth ? 'current-password' : 'off'}
              autoCapitalize="none"
              spellCheck={false}
              dir="ltr"
              value={confirm}
              onChange={e => setConfirm(e.target.value)}
            />
          </div>
          <AlertDialogFooter>
            <AlertDialogCancel disabled={remove.isPending}>{t('common.cancel')}</AlertDialogCancel>
            <AlertDialogAction
              variant="destructive"
              disabled={!ready || remove.isPending}
              onClick={e => {
                // Kept open until the request settles, so a wrong password can be retried.
                e.preventDefault()
                remove.mutate()
              }}
            >
              {remove.isPending ? t('deleteAccount.deleting') : t('deleteAccount.button')}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </Card>
  )
}
