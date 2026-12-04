import { useCallback, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import {
  LanguagesIcon,
  SendIcon,
  VideoIcon,
  ListIcon,
  DatabaseBackupIcon,
  SaveIcon,
  UploadIcon,
  Trash2Icon,
  DownloadIcon,
  UsersIcon,
  UtensilsIcon,
} from 'lucide-react'

import { ApiError, api } from '@/lib/api'
import { needsModel } from '@/lib/settings-form'
import { PlatformError, platform } from '@/lib/platform'
import type { AiProvider, AppConfig } from '@/types'
import { ExternalLink } from '@/components/external-link'
import { useSession } from '@/hooks/use-session'
import { AccountCard } from '@/components/settings/account-card'
import { NotificationsCard } from '@/components/settings/notifications-card'
import { UsersCard } from '@/components/settings/users-card'
import { DevicesCard } from '@/components/settings/devices-card'
import { DeleteAccountCard } from '@/components/settings/delete-account-card'
import { AiProvidersCard } from '@/components/settings/ai-providers-card'
import { AiTasksCard } from '@/components/settings/ai-tasks-card'

import { Card, CardContent, CardHeader, CardTitle, CardDescription } from '@/components/ui/card'
import { Label } from '@/components/ui/label'
import { Input } from '@/components/ui/input'
import { Button } from '@/components/ui/button'
import { Switch } from '@/components/ui/switch'
import { ScreenHeading } from '@/components/screen-heading'
import { useNativeConfirm } from '@/components/ui/native-confirm'

type Draft = Partial<AppConfig>

function useDraft(loaded: AppConfig | undefined) {
  const [draft, setDraft] = useState<Draft>({})

  function get<K extends keyof AppConfig>(key: K): AppConfig[K] {
    if (key in draft) return draft[key] as AppConfig[K]
    return (loaded?.[key] ?? '') as AppConfig[K]
  }

  function set<K extends keyof AppConfig>(key: K, value: AppConfig[K]) {
    setDraft(prev => ({ ...prev, [key]: value }))
  }

  function reset() {
    setDraft({})
  }

  const dirty = Object.keys(draft).length > 0

  return { get, set, reset, draft, dirty }
}

function FieldHint({ children }: { children: React.ReactNode }) {
  return <p className="text-xs text-muted-foreground mt-1">{children}</p>
}

function Field({ label, hint, children }: { label: string; hint?: React.ReactNode; children: React.ReactNode }) {
  return (
    <div className="flex flex-col gap-1.5">
      <Label>{label}</Label>
      {children}
      {hint && <FieldHint>{hint}</FieldHint>}
    </div>
  )
}

export function SettingsPage() {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const { data: session, isLoading: sessionLoading } = useSession()
  const isAdmin = session?.is_admin ?? false
  const localAuth = session?.local_auth_enabled ?? false

  // /api/me does not say whether app sign-in is on; the login page's status does.
  const authStatus = useQuery({
    queryKey: ['authStatus'],
    queryFn: api.authStatus,
    retry: false,
    enabled: isAdmin,
  })

  const { data: loaded, isLoading: configLoading } = useQuery({
    queryKey: ['config'],
    queryFn: () => api.getConfig(),
    // Instance configuration holds the API keys, so the server refuses it to
    // non-admins. Not asking avoids a pointless 403 on every visit.
    enabled: isAdmin,
  })

  const { get, set, reset, draft, dirty } = useDraft(loaded)

  const [providers, setProvidersState] = useState<AiProvider[] | null>(null)

  const setProviders = useCallback(
    (next: AiProvider[]) => {
      // Adopting the server's registry on first render is not an edit, so
      // only a later change marks the form dirty and gets saved.
      if (providers !== null) set('ai_providers', JSON.stringify(next))
      setProvidersState(next)
    },
    [providers, set],
  )

  const [saving, setSaving] = useState(false)
  const [showModelErrors, setShowModelErrors] = useState(false)
  const [cookiesUploading, setCookiesUploading] = useState(false)
  const [confirm, confirmDialog] = useNativeConfirm()
  const cookiesFileRef = useRef<HTMLInputElement>(null)
  const importFileRef = useRef<HTMLInputElement>(null)

  async function handleSave() {
    if (!dirty) return
    // A provider without a model fails every import; the server refuses it too.
    if ('ai_providers' in draft && providers?.some(needsModel)) {
      setShowModelErrors(true)
      toast.error(t('aiProviders.modelRequiredToast'))
      return
    }
    setSaving(true)
    try {
      await api.saveConfig(draft)
      setShowModelErrors(false)
      toast.success('Settings saved')
      if (providers) {
        queryClient.setQueryData(
          ['aiProviders'],
          (current: { providers: AiProvider[] } | undefined) =>
            current ? { ...current, providers } : current,
        )
      }
      reset()
      await queryClient.invalidateQueries({ queryKey: ['config'] })
      await queryClient.invalidateQueries({ queryKey: ['aiProviders'] })
      // The session lists the set-up upload targets (Mealie/Tandoor URL and token), which this save may change.
      await queryClient.invalidateQueries({ queryKey: ['session'] })
    } catch (err) {
      if (err instanceof ApiError && err.code === 'provider_model_required') {
        setShowModelErrors(true)
        toast.error(t('aiProviders.modelRequiredToast'))
      } else {
        toast.error(err instanceof Error ? err.message : 'Failed to save settings')
      }
    } finally {
      setSaving(false)
    }
  }

  async function handleCookiesUpload(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0]
    if (!file) return
    e.target.value = ''
    setCookiesUploading(true)
    try {
      const result = await api.uploadCookies(file)
      toast.success(result.message)
      await queryClient.invalidateQueries({ queryKey: ['config'] })
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Failed to upload cookies file')
    } finally {
      setCookiesUploading(false)
    }
  }

  async function handleDeleteCookies() {
    const confirmed = await confirm({
      title: 'Delete cookies file?',
      message: 'This will remove the uploaded cookies file. Downloads that required authentication may start failing.',
      confirmLabel: 'Delete',
      destructive: true,
    })
    if (!confirmed) return
    try {
      const result = await api.deleteCookies()
      toast.success(result.message)
      await queryClient.invalidateQueries({ queryKey: ['config'] })
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Failed to delete cookies')
    }
  }

  async function handleExport() {
    try {
      const data = await api.exportSettings()
      const date = new Date().toISOString().slice(0, 10).replace(/-/g, '')
      await platform.download({
        bytes: new TextEncoder().encode(JSON.stringify(data, null, 2)),
        filename: `settings-${date}.json`,
        mimeType: 'application/json',
      })
    } catch (err) {
      if (err instanceof PlatformError) toast.error(t('platform.downloadFailed'))
      else toast.error(err instanceof Error && err.message ? err.message : t('common.exportFailed'))
    }
  }

  async function handleImport(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0]
    if (!file) return
    e.target.value = ''
    try {
      const text = await file.text()
      const parsed: unknown = JSON.parse(text)
      await api.importSettings(parsed)
      toast.success('Settings imported successfully')
      reset()
      await queryClient.invalidateQueries({ queryKey: ['config'] })
      await queryClient.invalidateQueries({ queryKey: ['session'] })
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Failed to import settings')
    }
  }

  // null until the providers card has adopted the server's (already migrated)
  // registry, so an unedited page never saves a list it has not seen.
  const providerRows = providers ?? []
  const libraryEnabled = get('library_enabled') !== 'false'
  const mealieEnabled = get('mealie_enabled') === 'true'
  const tandoorEnabled = get('tandoor_enabled') === 'true'
  const confirmBeforeUpload = get('confirm_before_upload') === 'true'
  // Default on: the lookup needs no key, so only an explicit 'false' means off.
  const nutritionLookupEnabled = get('nutrition_lookup_enabled') !== 'false'
  const hasCookiesFile = Boolean(loaded?.yt_dlp_cookies_file)

  // Every state opens with the same heading block, so React keeps its h1 from loading to loaded: route focus
  // stays on it, and TalkBack does not read a replaced heading a second time.
  const header = (subtitle: string) => (
    <div>
      <ScreenHeading className="text-xl font-semibold">{t('nav.settings')}</ScreenHeading>
      <p className="text-sm text-muted-foreground mt-1">{subtitle}</p>
    </div>
  )

  if (sessionLoading || (isAdmin && configLoading)) {
    return <div className="mx-auto max-w-2xl px-4 py-6 flex flex-col gap-6">{header(t('settingsPage.loading'))}</div>
  }

  // Non-admins get their own account and nothing else: everything below is
  // instance-wide, and the server refuses it to them anyway.
  if (!isAdmin) {
    return (
      <div className="mx-auto max-w-2xl px-4 py-6 flex flex-col gap-6">
        {header(t('settingsPage.subtitleUser'))}
        <NotificationsCard />
        {localAuth && session && <AccountCard username={session.user} />}
        {session && <DeleteAccountCard username={session.user} localAuth={localAuth} />}
      </div>
    )
  }

  return (
    <div className="mx-auto max-w-2xl px-4 py-6 pb-24 flex flex-col gap-6">
      {header(t('settingsPage.subtitle'))}
      {confirmDialog}

      <AiProvidersCard
        providers={providers}
        onChange={setProviders}
        showModelErrors={showModelErrors}
      />

      <AiTasksCard providers={providerRows} get={get} set={set} />

      {/* Nutrition */}
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <UtensilsIcon className="size-4" />
            Nutrition lookup
          </CardTitle>
          <CardDescription>
            Ingredients are costed from a built-in table first. Anything it does not
            recognise can be looked up live in Open Food Facts.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <div className="flex items-center gap-3">
            <Switch
              id="nutrition_lookup_enabled"
              checked={nutritionLookupEnabled}
              onCheckedChange={checked =>
                set('nutrition_lookup_enabled', checked ? 'true' : 'false')
              }
            />
            <div>
              <Label htmlFor="nutrition_lookup_enabled">
                Look unknown ingredients up in Open Food Facts
              </Label>
              <p className="text-xs text-muted-foreground">
                An{' '}
                <ExternalLink
                  href="https://world.openfoodfacts.org/"
                  rel="noreferrer"
                  className="underline underline-offset-2 hover:text-foreground"
                >
                  open food database
                </ExternalLink>{' '}
                with worldwide coverage. No API key or account needed. Turn this
                off for a fully offline instance; the built-in table keeps
                working either way.
              </p>
            </div>
          </div>
        </CardContent>
      </Card>

      {/* Recipe Language */}
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <LanguagesIcon className="size-4" />
            Recipe Language
          </CardTitle>
        </CardHeader>
        <CardContent className="grid grid-cols-1 sm:grid-cols-2 gap-4">
          <Field
            label="Recipe Language"
            hint="Language the final recipe is written in. Leave empty to keep each recipe in its own language."
          >
            <Input
              type="text"
              placeholder="Original language"
              value={get('recipe_lang')}
              onChange={e => set('recipe_lang', e.target.value)}
            />
          </Field>
          <Field
            label="Transcription Code"
            hint={
              <>
                Two-letter code to translate recipes into (e.g. <code className="font-mono text-xs">he</code>, <code className="font-mono text-xs">en</code>). Leave empty to keep the original language and detect speech automatically.
              </>
            }
          >
            <Input
              type="text"
              placeholder="auto"
              value={get('target_language')}
              onChange={e => set('target_language', e.target.value)}
            />
          </Field>
        </CardContent>
      </Card>

      {/* Recipe Export */}
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <SendIcon className="size-4" />
            Recipe Export
          </CardTitle>
          <CardDescription>
            Where finished recipes get saved. Each enabled destination receives every recipe.
          </CardDescription>
        </CardHeader>
        <CardContent className="flex flex-col gap-4">
          <div className="flex items-center justify-between gap-3 rounded-lg border px-4 py-3">
            <div>
              <p className="text-sm font-medium">The Chef library (built in)</p>
              <p className="text-xs text-muted-foreground">
                Save every extracted recipe to this app&apos;s own library, planner and shopping list.
              </p>
            </div>
            <Switch
              checked={libraryEnabled}
              onCheckedChange={checked => set('library_enabled', checked ? 'true' : 'false')}
              aria-label="Enable the built-in library"
            />
          </div>
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
            {/* Mealie */}
            <Card className={mealieEnabled ? '' : 'opacity-60'}>
              <CardHeader>
                <div className="flex items-center justify-between">
                  <CardTitle className="text-sm">Mealie</CardTitle>
                  <Switch
                    checked={mealieEnabled}
                    onCheckedChange={checked =>
                      set('mealie_enabled', checked ? 'true' : 'false')
                    }
                    aria-label="Enable Mealie export"
                  />
                </div>
                <CardDescription className="text-xs">
                  {mealieEnabled ? 'Enabled' : 'Disabled'}
                </CardDescription>
              </CardHeader>
              <CardContent className="flex flex-col gap-3">
                <Field label="Mealie URL">
                  <Input
                    type="url"
                    placeholder="http://localhost:9925"
                    autoComplete="off"
                    inputMode="url"
                    enterKeyHint="done"
                    autoCapitalize="off"
                    autoCorrect="off"
                    spellCheck={false}
                    value={get('mealie_host')}
                    onChange={e => set('mealie_host', e.target.value)}
                  />
                </Field>
                <Field label="Mealie API Key">
                  <Input
                    type="password"
                    placeholder="Your Mealie API key"
                    autoComplete="off"
                    value={get('mealie_api_key')}
                    onChange={e => set('mealie_api_key', e.target.value)}
                  />
                </Field>
              </CardContent>
            </Card>

            {/* Tandoor */}
            <Card className={tandoorEnabled ? '' : 'opacity-60'}>
              <CardHeader>
                <div className="flex items-center justify-between">
                  <CardTitle className="text-sm">Tandoor</CardTitle>
                  <Switch
                    checked={tandoorEnabled}
                    onCheckedChange={checked =>
                      set('tandoor_enabled', checked ? 'true' : 'false')
                    }
                    aria-label="Enable Tandoor export"
                  />
                </div>
                <CardDescription className="text-xs">
                  {tandoorEnabled ? 'Enabled' : 'Disabled'}
                </CardDescription>
              </CardHeader>
              <CardContent className="flex flex-col gap-3">
                <Field label="Tandoor URL">
                  <Input
                    type="url"
                    placeholder="https://tandoor.example.com"
                    autoComplete="off"
                    inputMode="url"
                    enterKeyHint="done"
                    autoCapitalize="off"
                    autoCorrect="off"
                    spellCheck={false}
                    value={get('tandoor_host')}
                    onChange={e => set('tandoor_host', e.target.value)}
                  />
                </Field>
                <Field label="Tandoor API Key">
                  <Input
                    type="password"
                    placeholder="Your Tandoor API key"
                    autoComplete="off"
                    value={get('tandoor_api_key')}
                    onChange={e => set('tandoor_api_key', e.target.value)}
                  />
                </Field>
              </CardContent>
            </Card>
          </div>

          {!libraryEnabled && !mealieEnabled && !tandoorEnabled && (
            <div className="rounded-lg border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-sm text-amber-700 dark:text-amber-400">
              <strong>No recipe destination is enabled.</strong> Recipes will not be saved anywhere until you enable the library, Mealie or Tandoor.
            </div>
          )}

          <div className="flex items-center gap-3">
            <Switch
              id="confirm_before_upload"
              checked={confirmBeforeUpload}
              onCheckedChange={checked =>
                set('confirm_before_upload', checked ? 'true' : 'false')
              }
            />
            <div>
              <Label htmlFor="confirm_before_upload">Ask me before uploading</Label>
              <FieldHint>Show a preview of the recipe first, then upload once you confirm.</FieldHint>
            </div>
          </div>
        </CardContent>
      </Card>

      {/* Video Downloads */}
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <VideoIcon className="size-4" />
            Video Downloads (YouTube, Instagram, etc.)
          </CardTitle>
          <CardDescription>
            Configure authentication when downloads fail. YouTube may show bot-check errors; Instagram may block anonymous requests.
          </CardDescription>
        </CardHeader>
        <CardContent className="flex flex-col gap-4">
          <div className="flex flex-col gap-1.5">
            <Label>Upload Cookies File</Label>
            <div className="flex items-center gap-3 flex-wrap">
              <Button
                variant="outline"
                size="sm"
                disabled={cookiesUploading}
                onClick={() => cookiesFileRef.current?.click()}
              >
                <UploadIcon />
                {cookiesUploading ? 'Uploading…' : 'Choose cookies.txt file'}
              </Button>
              {hasCookiesFile && (
                <Button variant="destructive" size="sm" onClick={() => void handleDeleteCookies()}>
                  <Trash2Icon />
                  Delete cookies
                </Button>
              )}
              <span className="text-sm text-muted-foreground">
                {hasCookiesFile ? 'Cookies file configured' : 'No cookies file uploaded'}
              </span>
            </div>
            <input
              ref={cookiesFileRef}
              type="file"
              accept=".txt"
              className="hidden"
              onChange={handleCookiesUpload}
            />
            <FieldHint>
              Upload a Netscape-format cookies.txt file exported from your browser.{' '}
              <ExternalLink
                href="https://github.com/yt-dlp/yt-dlp/wiki/FAQ#how-do-i-pass-cookies-to-yt-dlp"
                rel="noreferrer"
                className="underline underline-offset-2 hover:text-foreground"
              >
                How to export cookies
              </ExternalLink>
            </FieldHint>
          </div>

          <div className="rounded-lg border border-border bg-muted/40 px-3 py-2 text-sm text-muted-foreground">
            <p className="font-medium text-foreground mb-1">How to get cookies:</p>
            <ol className="list-decimal list-inside space-y-0.5">
              <li>Install a browser extension like "Get cookies.txt LOCALLY" or "cookies.txt"</li>
              <li>Log into the video site in your browser (YouTube, Instagram, etc.)</li>
              <li>Use the extension to export cookies for that site</li>
              <li>Click "Choose cookies.txt file" above to upload the exported file</li>
            </ol>
          </div>
        </CardContent>
      </Card>

      {/* Queue */}
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <ListIcon className="size-4" />
            Queue
          </CardTitle>
        </CardHeader>
        <CardContent className="flex flex-col gap-4">
          <Field
            label="Max Concurrent Jobs"
            hint="Override with the MAX_CONCURRENT_JOBS environment variable."
          >
            <Input
              type="number"
              min={1}
              max={16}
              value={get('max_concurrent_jobs') || '3'}
              onChange={e => {
                const clamped = Math.min(16, Math.max(1, Number(e.target.value)))
                set('max_concurrent_jobs', String(clamped))
              }}
              className="w-28"
            />
          </Field>
        </CardContent>
      </Card>

      <NotificationsCard />

      {localAuth && session && (
        <>
          <AccountCard username={session.user} />
          <UsersCard currentUsername={session.user} />
        </>
      )}

      {!localAuth && (
        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2">
              <UsersIcon className="size-4" />
              Accounts
            </CardTitle>
            <CardDescription>
              Sign-in, accounts and admin rights come from your identity
              provider. Add or remove people there, and use its groups to
              decide who administers this instance.
            </CardDescription>
          </CardHeader>
        </Card>
      )}

      {session && <DeleteAccountCard username={session.user} localAuth={localAuth} />}

      {authStatus.data?.mobile_auth_enabled === true && <DevicesCard />}
      {authStatus.isError && (
        <p className="text-sm text-destructive">{t('users.devices.statusError')}</p>
      )}

      {/* Backup */}
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <DatabaseBackupIcon className="size-4" />
            Backup Settings
          </CardTitle>
          <CardDescription>
            Download your settings as a JSON file or restore them from a previous backup.
          </CardDescription>
        </CardHeader>
        <CardContent className="flex flex-col gap-4">
          <div className="flex flex-wrap gap-4">
            <div className="flex flex-col gap-1.5">
              <Button variant="outline" onClick={handleExport}>
                <DownloadIcon />
                Export
              </Button>
              <FieldHint>Saves everything, including API keys, to a file on your device.</FieldHint>
            </div>
            <div className="flex flex-col gap-1.5">
              <Button variant="outline" onClick={() => importFileRef.current?.click()}>
                <UploadIcon />
                Import
              </Button>
              <FieldHint>Restore from a previously exported file.</FieldHint>
              <input
                ref={importFileRef}
                type="file"
                accept=".json"
                className="hidden"
                onChange={handleImport}
              />
            </div>
          </div>
        </CardContent>
      </Card>

      {/* Sticky save bar */}
      {dirty && (
        <div className="fixed bottom-0 left-0 right-0 z-40 flex justify-end border-t border-border bg-background/90 px-4 py-3 backdrop-blur-sm">
          <Button onClick={handleSave} disabled={saving}>
            <SaveIcon />
            {saving ? 'Saving…' : 'Save Settings'}
          </Button>
        </div>
      )}
    </div>
  )
}
