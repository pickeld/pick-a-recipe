import { useId, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { AudioLinesIcon, ChefHatIcon, WorkflowIcon } from 'lucide-react'

import type { AiProvider, AppConfig } from '@/types'
import { ExternalLink } from '@/components/external-link'
import { ModelField } from '@/components/settings/ai-providers-card'
import { useCatalogFor } from '@/components/settings/use-catalog-for'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { NativeSelect } from '@/components/ui/native-select'

// The dialects that expose an OpenAI-compatible /audio/transcriptions endpoint.
const AUDIO_API_TYPES = ['openai', 'openai-compatible']

type Get = <K extends keyof AppConfig>(key: K) => AppConfig[K]
type Set = <K extends keyof AppConfig>(key: K, value: AppConfig[K]) => void

function Task({ icon, title, description, children }: {
  icon: ReactNode
  title: string
  description: string
  children: ReactNode
}) {
  return (
    <section className="flex flex-col gap-3 rounded-lg border border-border p-4">
      <div>
        <h3 className="flex items-center gap-2 text-sm font-medium">{icon}{title}</h3>
        <p className="mt-0.5 text-xs text-muted-foreground">{description}</p>
      </div>
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">{children}</div>
    </section>
  )
}

/** `children` gets the control's id, so the label names it. */
function Field({ label, hint, children }: { label: string; hint?: ReactNode; children: (id: string, label: string) => ReactNode }) {
  const id = useId()
  return (
    <div className="flex flex-col gap-1.5">
      <Label htmlFor={id}>{label}</Label>
      {children(id, label)}
      {hint && <p className="text-xs text-muted-foreground">{hint}</p>}
    </div>
  )
}

function Choice({ id, title, value, onChange, options }: {
  id: string
  /** The field's label: the native picker's heading in the app. */
  title: string
  value: string
  onChange: (value: string) => void
  options: { value: string; label: string }[]
}) {
  return (
    <NativeSelect id={id} title={title} value={value} onValueChange={onChange} className="w-full" options={options} />
  )
}

/** Which configured provider, and which of its models, does each job. */
export function AiTasksCard({ providers, get, set }: {
  providers: AiProvider[]
  get: Get
  set: Set
}) {
  const { t } = useTranslation()
  const catalogFor = useCatalogFor()
  const named = providers.filter(p => p.name.trim())
  const byId = (id: string) => named.find(p => p.id === id)

  // A provider that was renamed or removed leaves the saved id pointing
  // nowhere; the server falls back to the first, so the page shows the same.
  const extraction = byId(get('ai_extraction_provider') || get('llm_provider')) ?? named[0]

  const audioProviders = named.filter(p => AUDIO_API_TYPES.includes(p.api_type))
  const mode = get('transcription_mode') || 'local'
  const transcriber = mode === 'provider' ? byId(get('transcription_provider')) ?? audioProviders[0] : undefined
  const speechValue = mode === 'off' ? 'off' : transcriber ? `provider:${transcriber.id}` : 'local'

  const providerOptions = named.map(p => ({ value: p.id, label: p.name }))

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <WorkflowIcon className="size-4" />
          {t('aiTasks.title')}
        </CardTitle>
        <CardDescription>{t('aiTasks.description')}</CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-4">
        {named.length === 0 && (
          <p className="text-sm text-muted-foreground">{t('aiTasks.empty')}</p>
        )}

        {extraction && (
          <Task
            icon={<ChefHatIcon className="size-4" />}
            title={t('aiTasks.recipes')}
            description={t('aiTasks.recipesHint')}
          >
            <Field label={t('aiProviders.provider')}>
              {(id, label) => <Choice
                title={label}
                id={id}
                value={extraction.id}
                onChange={v => {
                  set('ai_extraction_provider', v)
                  set('ai_extraction_model', '')
                }}
                options={providerOptions}
              />}
            </Field>
            <ModelField
              catalog={catalogFor(extraction)}
              value={get('ai_extraction_model')}
              defaultModel={extraction.model}
              onChange={v => set('ai_extraction_model', v)}
              placeholder={t('aiTasks.defaultPlaceholder', { model: extraction.model || t('aiTasks.noneSet') })}
            />
          </Task>
        )}

        <Task
          icon={<AudioLinesIcon className="size-4" />}
          title={t('aiTasks.speech')}
          description={t('aiTasks.speechHint')}
        >
          <Field
            label={t('aiTasks.transcribeWith')}
            hint={transcriber ? t('aiTasks.fallbackHint') : undefined}
          >
            {(id, label) => <Choice
              title={label}
              id={id}
              value={speechValue}
              onChange={v => {
                if (v === 'off' || v === 'local') {
                  set('transcription_mode', v)
                  return
                }
                set('transcription_mode', 'provider')
                set('transcription_provider', v.slice('provider:'.length))
              }}
              options={[
                { value: 'off', label: t('aiTasks.off') },
                { value: 'local', label: t('aiTasks.localWhisper') },
                ...audioProviders.map(p => ({ value: `provider:${p.id}`, label: p.name })),
              ]}
            />}
          </Field>

          {transcriber ? (
            <ModelField
              catalog={catalogFor(transcriber)}
              task="transcription"
              value={get('transcription_model')}
              onChange={v => set('transcription_model', v)}
              placeholder={catalogFor(transcriber) === 'openrouter' ? 'openai/whisper-large-v3-turbo' : 'whisper-1'}
            />
          ) : speechValue === 'local' ? (
            <>
              <Field label={t('aiTasks.whisperModel')} hint={t('aiTasks.whisperHint')}>
                {(id, label) => <Choice
                  title={label}
                  id={id}
                  value={get('whisper_model') || 'small'}
                  onChange={v => set('whisper_model', v)}
                  options={(['tiny', 'base', 'small', 'medium', 'large-v3'] as const).map(value => ({ value, label: t(`aiTasks.whisper.${value}`) }))}
                />}
              </Field>
              <Field
                label={t('aiTasks.hfToken')}
                hint={
                  <>
                    {t('aiTasks.hfHint')}{' '}
                    <ExternalLink
                      href="https://huggingface.co/settings/tokens"
                      rel="noreferrer"
                      className="underline underline-offset-2 hover:text-foreground"
                    >
                      huggingface.co
                    </ExternalLink>
                  </>
                }
              >
                {id => <Input
                  id={id}
                  type="password"
                  placeholder="hf_..."
                  autoComplete="off"
                  value={get('hf_token')}
                  onChange={e => set('hf_token', e.target.value)}
                />}
              </Field>
            </>
          ) : null}
        </Task>
      </CardContent>
    </Card>
  )
}
