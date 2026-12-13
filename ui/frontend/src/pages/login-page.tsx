import { useEffect, useRef, useState } from 'react'
import { Navigate } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { Download, TriangleAlert } from 'lucide-react'
import { api } from '@/lib/api'
import {
  CODE_LENGTH,
  INVALID_EMAIL_MESSAGE,
  codeDigits,
  emailLooksValid,
  emailSignInError,
} from '@/lib/email-sign-in'
import { BrandLogo } from '@/components/brand-logo'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'
import { Input } from '@/components/ui/input'

type BeforeInstallPromptEvent = Event & {
  prompt: () => Promise<{ outcome: 'accepted' | 'dismissed' }>
}

function useInstallPrompt() {
  const [deferredPrompt, setDeferredPrompt] =
    useState<BeforeInstallPromptEvent | null>(null)
  const [installed, setInstalled] = useState(false)

  useEffect(() => {
    const onPrompt = (e: Event) => {
      setDeferredPrompt(e as BeforeInstallPromptEvent)
    }
    const onInstalled = () => {
      setInstalled(true)
      setDeferredPrompt(null)
    }
    window.addEventListener('beforeinstallprompt', onPrompt)
    window.addEventListener('appinstalled', onInstalled)
    return () => {
      window.removeEventListener('beforeinstallprompt', onPrompt)
      window.removeEventListener('appinstalled', onInstalled)
    }
  }, [])

  const install = async () => {
    if (!deferredPrompt) return
    const { outcome } = await deferredPrompt.prompt()
    if (outcome === 'accepted') {
      setDeferredPrompt(null)
    }
  }

  const isIosSafari = /iphone|ipad|ipod/i.test(navigator.userAgent) &&
    /safari/i.test(navigator.userAgent) &&
    !/(chrome|crios|fxios)/i.test(navigator.userAgent)

  const showInstall = !installed && !isIosSafari && deferredPrompt !== null

  return { showInstall, install }
}

function ErrorNotice({ message }: { message: string }) {
  return (
    <div
      role="alert"
      className="flex gap-2 rounded-lg border border-destructive/40 bg-destructive/10 px-3 py-2.5 text-sm text-destructive dark:border-destructive/30 dark:bg-destructive/20"
    >
      <TriangleAlert className="mt-0.5 size-4 shrink-0" />
      <span>{message}</span>
    </div>
  )
}

/** Sign in, or sign up, with an emailed code: no password. */
function EmailCodeForm() {
  const [email, setEmail] = useState('')
  const [code, setCode] = useState('')
  const [sentTo, setSentTo] = useState<string | null>(null)
  const [wait, setWait] = useState(0)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const codeInput = useRef<HTMLInputElement>(null)

  // The resend button unlocks when the server's cooldown has passed.
  useEffect(() => {
    if (wait <= 0) return
    const timer = window.setTimeout(() => setWait((n) => n - 1), 1000)
    return () => window.clearTimeout(timer)
  }, [wait])

  useEffect(() => {
    if (sentTo) codeInput.current?.focus()
  }, [sentTo])

  const ask = async (address: string) => {
    setError(null)
    setBusy(true)
    try {
      const reply = await api.emailCodeRequest(address)
      setSentTo(address)
      setCode('')
      setWait(reply.resend_in)
    } catch (err) {
      setError(emailSignInError(err))
    } finally {
      setBusy(false)
    }
  }

  const verify = async (digits: string) => {
    if (!sentTo || busy) return
    setError(null)
    setBusy(true)
    try {
      await api.emailCodeVerify(sentTo, digits)
      // Full reload rather than client-side navigation: the session cookie is
      // new, and every cached query was populated while signed out.
      // oxlint-disable-next-line no-restricted-properties -- a fresh session cookie needs a document load; /login is native_auth in parity.yaml
      window.location.href = '/'
    } catch (err) {
      setError(emailSignInError(err))
      setBusy(false)
    }
  }

  const onEmail = (event: React.FormEvent) => {
    event.preventDefault()
    if (!emailLooksValid(email)) {
      setError(INVALID_EMAIL_MESSAGE)
      return
    }
    void ask(email.trim())
  }

  if (!sentTo) {
    return (
      <form onSubmit={onEmail} className="flex flex-col gap-3" noValidate>
        {error && <ErrorNotice message={error} />}
        <div className="flex flex-col gap-1.5">
          <label htmlFor="email" className="text-sm font-medium text-foreground">
            Email
          </label>
          <Input
            id="email"
            name="email"
            type="email"
            inputMode="email"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            autoComplete="email"
            autoCapitalize="none"
            spellCheck={false}
            required
            autoFocus
          />
        </div>
        <Button type="submit" size="lg" className="w-full" disabled={busy}>
          {busy ? 'Sending…' : 'Email me a code'}
        </Button>
        <p className="text-center text-xs text-muted-foreground">
          New here? Enter your email and we will create your account. No password needed.
        </p>
      </form>
    )
  }

  return (
    <form
      onSubmit={(e) => {
        e.preventDefault()
        void verify(code)
      }}
      className="flex flex-col gap-3"
    >
      {error && <ErrorNotice message={error} />}
      <p className="text-sm text-foreground">
        We sent a {CODE_LENGTH}-digit code to <span className="font-medium break-all">{sentTo}</span>.
      </p>
      <div className="flex flex-col gap-1.5">
        <label htmlFor="code" className="text-sm font-medium text-foreground">
          Code
        </label>
        <Input
          id="code"
          name="code"
          ref={codeInput}
          value={code}
          onChange={(e) => {
            const digits = codeDigits(e.target.value)
            setCode(digits)
            if (digits.length === CODE_LENGTH) void verify(digits)
          }}
          inputMode="numeric"
          autoComplete="one-time-code"
          pattern="[0-9]*"
          maxLength={CODE_LENGTH + 4}
          className="text-center font-mono text-lg tracking-[0.4em]"
          required
        />
      </div>
      <Button type="submit" size="lg" className="w-full" disabled={busy || code.length !== CODE_LENGTH}>
        {busy ? 'Checking…' : 'Sign in'}
      </Button>
      <div className="flex items-center justify-between text-sm">
        <button
          type="button"
          className="text-muted-foreground underline-offset-2 hover:underline"
          onClick={() => {
            setSentTo(null)
            setError(null)
          }}
        >
          Use another email
        </button>
        <button
          type="button"
          className="text-muted-foreground underline-offset-2 hover:underline disabled:no-underline disabled:opacity-60"
          disabled={busy || wait > 0}
          onClick={() => void ask(sentTo)}
        >
          {wait > 0 ? `Send again in ${wait}s` : 'Send a new code'}
        </button>
      </div>
    </form>
  )
}

function PasswordForm() {
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [submitting, setSubmitting] = useState(false)

  const onSubmit = async (event: React.FormEvent) => {
    event.preventDefault()
    setError(null)
    setSubmitting(true)
    try {
      await api.localLogin(username, password)
      // Full reload rather than client-side navigation: the session cookie is
      // new, and every cached query was populated while signed out.
      // oxlint-disable-next-line no-restricted-properties -- a fresh session cookie needs a document load; /login is native_auth in parity.yaml
      window.location.href = '/'
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Sign-in failed.')
      setSubmitting(false)
    }
  }

  return (
    <form onSubmit={onSubmit} className="flex flex-col gap-3">
      {error && (
        <div
          role="alert"
          className="flex gap-2 rounded-lg border border-destructive/40 bg-destructive/10 px-3 py-2.5 text-sm text-destructive dark:border-destructive/30 dark:bg-destructive/20"
        >
          <TriangleAlert className="mt-0.5 size-4 shrink-0" />
          <span>{error}</span>
        </div>
      )}
      <div className="flex flex-col gap-1.5">
        <label htmlFor="username" className="text-sm font-medium text-foreground">
          Username
        </label>
        <Input
          id="username"
          name="username"
          value={username}
          onChange={(e) => setUsername(e.target.value)}
          autoComplete="username"
          autoCapitalize="none"
          spellCheck={false}
          required
          autoFocus
        />
      </div>
      <div className="flex flex-col gap-1.5">
        <label htmlFor="password" className="text-sm font-medium text-foreground">
          Password
        </label>
        <Input
          id="password"
          name="password"
          type="password"
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          autoComplete="current-password"
          required
        />
      </div>
      <Button type="submit" size="lg" className="w-full" disabled={submitting}>
        {submitting ? 'Signing in…' : 'Sign in'}
      </Button>
    </form>
  )
}

export function LoginPage() {
  const { data, isLoading } = useQuery({
    queryKey: ['authStatus'],
    queryFn: api.authStatus,
    retry: false,
  })

  const { showInstall, install } = useInstallPrompt()

  const ssoEnabled = data?.sso_enabled ?? true
  const ssoProviderName = data?.sso_provider_name || 'SSO'
  const localAuth = data?.local_auth_enabled ?? false
  const emailAuth = data?.email_auth ?? false

  // A fresh instance has no account yet, so there is nothing to sign in to.
  if (data?.setup_required) {
    return <Navigate to="/setup" replace />
  }

  return (
    <div className="flex min-h-svh items-center justify-center bg-background p-4">
      <div className="flex w-full max-w-sm flex-col items-center gap-6">
        <div className="flex flex-col items-center gap-3">
          <BrandLogo className="size-20" />
          <div className="text-center">
            <h1 className="text-xl font-semibold tracking-tight text-foreground">
              Pick-a-Recipe
            </h1>
            <p className="text-sm text-muted-foreground">
              Extract recipes from social media videos
            </p>
          </div>
        </div>

        <Card className="w-full">
          <CardContent className="flex flex-col gap-3 pt-4">
            {isLoading ? (
              <div className="h-9 w-full animate-pulse rounded-lg bg-muted" />
            ) : emailAuth ? (
              <EmailCodeForm />
            ) : localAuth ? (
              <PasswordForm />
            ) : ssoEnabled ? (
              <Button asChild size="lg" className="w-full">
                <a href="/auth/login">Sign in with {ssoProviderName}</a>
              </Button>
            ) : (
              <div
                role="alert"
                className="flex gap-2 rounded-lg border border-destructive/40 bg-destructive/10 px-3 py-2.5 text-sm text-destructive dark:border-destructive/30 dark:bg-destructive/20"
              >
                <TriangleAlert className="mt-0.5 size-4 shrink-0" />
                <span>
                  Single sign-on is not configured on this server. Set{' '}
                  <code className="rounded bg-destructive/15 px-1 font-mono text-xs">
                    OIDC_ISSUER_URL
                  </code>
                  ,{' '}
                  <code className="rounded bg-destructive/15 px-1 font-mono text-xs">
                    OIDC_CLIENT_ID
                  </code>{' '}
                  and{' '}
                  <code className="rounded bg-destructive/15 px-1 font-mono text-xs">
                    OIDC_CLIENT_SECRET
                  </code>
                  , or drop{' '}
                  <code className="rounded bg-destructive/15 px-1 font-mono text-xs">
                    AUTH_MODE
                  </code>{' '}
                  to use local accounts instead.
                </span>
              </div>
            )}

            {showInstall && (
              <Button
                variant="secondary"
                size="lg"
                className="w-full"
                onClick={() => void install()}
              >
                <Download />
                Install App
              </Button>
            )}
          </CardContent>
        </Card>
      </div>
    </div>
  )
}
