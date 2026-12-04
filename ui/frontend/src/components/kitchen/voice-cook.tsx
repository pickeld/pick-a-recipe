import { useId } from 'react'
import { useTranslation } from 'react-i18next'
import { Mic, MicOff, Volume2, VolumeX } from 'lucide-react'

import type { VoiceCook } from '@/hooks/use-voice-cook'
import { platform } from '@/lib/platform'
import { cn } from '@/lib/utils'
import { Button } from '@/components/ui/button'
import { Label } from '@/components/ui/label'
import { Switch } from '@/components/ui/switch'

export function VoiceToggle({ voice }: { voice: VoiceCook }) {
  const { t } = useTranslation()
  if (!voice.offered) return null
  return (
    <Button variant="ghost" size="icon" onClick={voice.toggle} aria-pressed={voice.enabled} title={voice.enabled ? t('voice.on') : t('voice.off')}>
      {voice.enabled ? <Volume2 /> : <VolumeX className="opacity-50" />}
    </Button>
  )
}

/** Why the mic isn't offered, under the header, with the one action that can fix it. */
export function VoiceNote({ voice }: { voice: VoiceCook }) {
  const { t } = useTranslation()
  const status = voice.status
  if (!voice.enabled || !status || status.listen) return null
  const reason = status.listenReason
  return (
    <div role="status" className="flex flex-wrap items-center gap-2 border-b bg-muted/50 px-4 py-2 text-sm text-muted-foreground">
      <MicOff className="size-4 shrink-0" />
      <p className="flex-1">
        {reason === 'no_model' ? t('voice.noModel', { language: t(`voice.language.${voice.lang}`) })
          : reason === 'permission' ? t('voice.micOff') : t('voice.unsupported')}
      </p>
      {reason === 'no_model' && status.modelDownload && (
        <Button variant="outline" size="sm" onClick={() => void voice.downloadModel()}>{t('voice.download')}</Button>
      )}
      {reason === 'permission' && (
        <Button variant="outline" size="sm" onClick={() => platform.voice.openSettings()}>{t('voice.openSettings')}</Button>
      )}
    </div>
  )
}

/** The big mic, bottom centre above the step buttons, with what it heard, the answer and any hint. */
export function VoicePanel({ voice }: { voice: VoiceCook }) {
  const { t } = useTranslation()
  const switchId = useId()
  if (!voice.enabled) return null
  const listening = voice.state === 'listening'
  const canListen = !!voice.status?.listen
  const hint = voice.hint
  return (
    <div className="flex flex-col items-center gap-2 border-t px-4 py-3">
      {canListen && (
        <button
          type="button"
          onClick={voice.tapMic}
          aria-pressed={listening}
          aria-label={listening ? t('voice.stopListening') : t('voice.listen')}
          className={cn(
            'flex size-18 items-center justify-center rounded-full border-2 transition-colors focus-visible:ring-3 focus-visible:ring-ring/50 focus-visible:outline-none',
            listening
              ? 'animate-pulse border-primary bg-primary text-primary-foreground ring-4 ring-primary/30 motion-reduce:animate-none'
              : 'border-primary/40 bg-primary/10 text-primary hover:bg-primary/20',
          )}
        >
          <Mic className="size-8" />
        </button>
      )}
      <div aria-live="polite" className="grid min-h-5 justify-items-center gap-1 text-center text-sm">
        {voice.heard && <p className="text-muted-foreground" dir={voice.dir ?? 'auto'}>“{voice.heard}”</p>}
        {voice.reply && <p className="font-medium" dir={voice.dir ?? 'auto'}>{voice.reply}</p>}
        {hint && (
          <p className={hint === 'downloading' ? 'text-muted-foreground' : 'text-destructive'}>
            {hint === 'timerFailed' ? t('timers.failed') : hint === 'downloading' ? t('voice.downloading') : t(`voice.errors.${hint}`)}
            {hint === 'permission_denied' && (
              <Button variant="link" size="sm" className="h-auto px-1" onClick={() => platform.voice.openSettings()}>{t('voice.openSettings')}</Button>
            )}
          </p>
        )}
      </div>
      {canListen && (
        <div className="flex items-center gap-2 text-sm">
          <Switch id={switchId} dir="ltr" checked={voice.autoListen} onCheckedChange={voice.setAutoListen} />
          <Label htmlFor={switchId}>{t('voice.listenAfterStep')}</Label>
        </div>
      )}
    </div>
  )
}
