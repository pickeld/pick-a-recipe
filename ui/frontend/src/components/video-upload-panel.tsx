import { useEffect, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Loader2, Upload, X } from 'lucide-react'
import { toast } from 'sonner'

import { api, signInAgain } from '@/lib/api'
import { appNavigate } from '@/lib/native/navigation'
import {
  DEFAULT_MAX_UPLOAD_BYTES, UploadError, newIdempotencyKey, sendVideo, uploadErrorKey,
} from '@/lib/video-upload'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Progress } from '@/components/ui/progress'
import { Textarea } from '@/components/ui/textarea'

/** A busy server (409, or 503 busy) is retried on its own this many times before the user is asked. */
const AUTO_RETRIES = 3
/** Longer waits than this are left to the user instead of retried on their own. */
const AUTO_RETRY_MAX_WAIT = 60

type Phase =
  | { kind: 'idle' }
  | { kind: 'sending'; fraction: number }
  | { kind: 'waiting'; until: number; auto: boolean; error: UploadError }
  | { kind: 'failed'; error: UploadError }

const mib = (bytes: number) => Math.max(1, Math.round(bytes / (1024 * 1024)))

/**
 * Sends a video file from this device to the extraction pipeline (POST /api/jobs/upload), then
 * opens its job like a link import. In the app the file input opens the native picker.
 */
export function VideoUploadPanel() {
  const { t } = useTranslation()
  const [file, setFile] = useState<File | null>(null)
  const [title, setTitle] = useState('')
  const [text, setText] = useState('')
  const [phase, setPhase] = useState<Phase>({ kind: 'idle' })
  const [now, setNow] = useState(() => Date.now())
  // One key per upload: a new file or new fields make a new upload, a retry reuses it.
  const key = useRef<string | null>(null)
  const abort = useRef<AbortController | null>(null)
  const autoRetries = useRef(0)
  const inputRef = useRef<HTMLInputElement>(null)
  const limits = useQuery({ queryKey: ['jobs', 'upload-limits'], queryFn: api.uploadLimits, staleTime: 60 * 60 * 1000, retry: 1 })
  // A too_large answer carries the server's limit too, should it differ from the one fetched.
  const [learnedMax, setLearnedMax] = useState<number | null>(null)
  const maxBytes = learnedMax ?? limits.data?.max_bytes ?? DEFAULT_MAX_UPLOAD_BYTES
  const maxMinutes = Math.floor((limits.data?.max_seconds ?? 20 * 60) / 60)

  const sending = phase.kind === 'sending'
  const waitLeft = phase.kind === 'waiting' ? Math.max(0, Math.ceil((phase.until - now) / 1000)) : 0
  const tooLarge = file !== null && file.size > maxBytes

  const changed = () => {
    key.current = null
    autoRetries.current = 0
    if (!sending) setPhase({ kind: 'idle' })
  }

  const send = async () => {
    if (!file || tooLarge || file.size === 0) return
    key.current ??= newIdempotencyKey()
    const controller = new AbortController()
    abort.current = controller
    setPhase({ kind: 'sending', fraction: 0 })
    try {
      const job = await sendVideo({
        file, fileName: file.name, title, text, idempotencyKey: key.current, signal: controller.signal,
        onProgress: (fraction) => setPhase({ kind: 'sending', fraction }),
      })
      key.current = null
      autoRetries.current = 0
      // In app mode this screen stays mounted under the job; a second tap must not resend the file.
      setFile(null)
      setTitle('')
      setText('')
      if (inputRef.current) inputRef.current.value = ''
      setPhase({ kind: 'idle' })
      toast.success(t('import.sentToPipeline'))
      appNavigate(`/jobs/${encodeURIComponent(job.job_id)}`)
    } catch (e) {
      if (e instanceof DOMException && e.name === 'AbortError') {
        setPhase({ kind: 'idle' })
        return
      }
      const error = e instanceof UploadError ? e : new UploadError(0, 'network', String(e))
      if (error.maxBytes) setLearnedMax(error.maxBytes)
      if (error.status === 401) {
        setPhase({ kind: 'failed', error })
        signInAgain()
        return
      }
      if (error.retryAfter !== null) {
        const auto = error.code === 'busy' && error.retryAfter <= AUTO_RETRY_MAX_WAIT && autoRetries.current < AUTO_RETRIES
        if (auto) autoRetries.current += 1
        setNow(Date.now())
        setPhase({ kind: 'waiting', until: Date.now() + error.retryAfter * 1000, auto, error })
        return
      }
      setPhase({ kind: 'failed', error })
    } finally {
      if (abort.current === controller) abort.current = null
    }
  }

  // The Retry-After countdown; an automatic retry sends again when it ends.
  useEffect(() => {
    if (phase.kind !== 'waiting') return
    const timer = window.setInterval(() => setNow(Date.now()), 1000)
    return () => window.clearInterval(timer)
  }, [phase.kind])
  const sendRef = useRef(send)
  useEffect(() => { sendRef.current = send })
  useEffect(() => {
    if (phase.kind === 'waiting' && phase.auto && waitLeft === 0) void sendRef.current()
  }, [phase, waitLeft])

  // Leaving the page cancels an upload in flight.
  useEffect(() => () => abort.current?.abort(), [])

  const error = phase.kind === 'failed' || phase.kind === 'waiting' ? phase.error : null
  const errorKey = error ? uploadErrorKey(error) : null

  return (
    <div className="grid gap-3">
      <p className="text-sm text-muted-foreground">{t('import.video.hint', { size: mib(maxBytes), minutes: maxMinutes })}</p>
      <div className="grid gap-1.5">
        <Label htmlFor="video-file">{t('import.video.file')}</Label>
        <Input
          id="video-file"
          ref={inputRef}
          type="file"
          accept="video/*"
          disabled={sending}
          onChange={(e) => {
            setFile(e.target.files?.[0] ?? null)
            changed()
          }}
        />
        {file && (
          <p className={tooLarge ? 'text-sm text-destructive' : 'text-xs text-muted-foreground'} data-testid="video-file-size">
            {tooLarge
              ? t('import.video.errors.too_large_local', { size: mib(file.size), max: mib(maxBytes) })
              : t('import.video.size', { size: mib(file.size) })}
          </p>
        )}
      </div>
      <div className="grid gap-1.5">
        <Label htmlFor="video-title">{t('import.video.title')}</Label>
        <Input id="video-title" dir="auto" maxLength={250} value={title} disabled={sending}
          onChange={(e) => { setTitle(e.target.value); changed() }} />
      </div>
      <div className="grid gap-1.5">
        <Label htmlFor="video-caption">{t('import.video.caption')}</Label>
        <Textarea id="video-caption" dir="auto" rows={3} maxLength={4000} value={text} disabled={sending}
          placeholder={t('import.video.captionHint')} onChange={(e) => { setText(e.target.value); changed() }} />
      </div>

      {phase.kind === 'sending' && (
        <div className="grid gap-1.5" data-testid="video-upload-progress">
          <Progress value={Math.round(phase.fraction * 100)} aria-label={t('import.video.progress')} />
          <p className="flex items-center gap-2 text-sm text-muted-foreground" aria-live="polite">
            <Loader2 className="size-4 animate-spin" />
            {phase.fraction >= 1 ? t('import.video.checking') : t('import.video.sending', { percent: Math.round(phase.fraction * 100) })}
          </p>
        </div>
      )}

      {errorKey && (
        <p className="text-sm text-destructive" role="alert" data-testid="video-upload-error">
          {t(`import.video.errors.${errorKey}`)}
          {error?.maxBytes ? ' ' + t('import.video.limit', { max: mib(error.maxBytes) }) : ''}
          {phase.kind === 'waiting' && waitLeft > 0 && ' ' + t(phase.auto ? 'import.video.retryingIn' : 'import.video.retryIn', { count: waitLeft })}
        </p>
      )}

      <div className="flex flex-wrap justify-end gap-2">
        {sending || (phase.kind === 'waiting' && phase.auto) ? (
          <Button variant="outline" onClick={() => {
            abort.current?.abort()
            autoRetries.current = 0
            setPhase({ kind: 'idle' })
          }}>
            <X className="size-4" />{t('common.cancel')}
          </Button>
        ) : (
          <Button disabled={!file || tooLarge || file.size === 0 || waitLeft > 0} onClick={() => void send()}>
            <Upload className="size-4" />{phase.kind === 'idle' ? t('import.video.send') : t('import.video.tryAgain')}
          </Button>
        )}
      </div>
    </div>
  )
}
