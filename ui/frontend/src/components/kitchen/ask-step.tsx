import { useEffect, useId, useRef, useState, type FormEvent, type KeyboardEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { Loader2, MessageCircleQuestion, X } from 'lucide-react'

import { errorText } from '@/components/kitchen/bits'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { ASK_QUESTION_MAX, askAvailability, askFailure, askLanguage, canAsk, cleanQuestion, type AskFailure } from '@/lib/ask-step'
import { kitchen, type UnitSystem } from '@/lib/kitchen'

type Props = { recipeId: string; step: number; servings: number | null; units: UnitSystem }

/**
 * "Ask about this step": one short question to the AI provider about the step on screen. Remount it per step
 * (a `key`): an answer belongs to its step. The answer is rendered as a text node, never as markup.
 */
export function AskStep({ recipeId, step, servings, units }: Props) {
  const { t, i18n } = useTranslation()
  const [open, setOpen] = useState(false)
  const [question, setQuestion] = useState('')
  const [pending, setPending] = useState(false)
  const [answer, setAnswer] = useState<string | null>(null)
  const [failure, setFailure] = useState<{ kind: AskFailure; message: string } | null>(null)
  const [hidden, setHidden] = useState(askAvailability.isUnavailable)
  const trigger = useRef<HTMLButtonElement>(null)
  const field = useRef<HTMLInputElement>(null)
  const inFlight = useRef<AbortController | null>(null)
  const refocus = useRef(false)
  const fieldId = useId()

  useEffect(() => () => inFlight.current?.abort(), [])
  useEffect(() => {
    if (open || !refocus.current) return
    refocus.current = false
    trigger.current?.focus()
  }, [open])

  if (hidden) return null

  const close = () => {
    inFlight.current?.abort()
    inFlight.current = null
    setPending(false)
    setAnswer(null)
    setFailure(null)
    setQuestion('')
    if (askAvailability.isUnavailable()) return setHidden(true)
    refocus.current = true
    setOpen(false)
  }

  const submit = async (e: FormEvent) => {
    e.preventDefault()
    if (!canAsk(question) || pending) return
    const controller = new AbortController()
    inFlight.current = controller
    setPending(true)
    setAnswer(null)
    setFailure(null)
    // Closes the on-screen keyboard, so the answer has the room.
    field.current?.blur()
    try {
      const reply = await kitchen.askStep(
        recipeId, { step, question: cleanQuestion(question), lang: askLanguage(i18n.language) }, { servings, units }, controller.signal)
      if (!controller.signal.aborted) setAnswer(reply.answer)
    } catch (err) {
      if (controller.signal.aborted) return
      const kind = askFailure(err)
      if (kind === 'unavailable') askAvailability.markUnavailable()
      setFailure({ kind, message: errorText(err) })
    } finally {
      if (inFlight.current === controller) {
        inFlight.current = null
        setPending(false)
      }
    }
  }

  // Escape closes the panel here instead of leaving cook mode.
  const onKeyDown = (e: KeyboardEvent) => {
    if (e.key !== 'Escape') return
    e.preventDefault()
    close()
  }

  if (!open) {
    return (
      <Button ref={trigger} variant="outline" className="justify-self-start" onClick={() => setOpen(true)} data-testid="ask-step-open">
        <MessageCircleQuestion className="size-4" aria-hidden="true" />{t('cook.ask.open')}
      </Button>
    )
  }

  const failureText = failure && (
    failure.kind === 'unavailable' ? t('cook.ask.unavailable') : failure.kind === 'busy' ? t('cook.ask.busy') : failure.message)

  return (
    <section aria-label={t('cook.ask.open')} className="grid gap-3 rounded-xl border bg-muted/30 p-4" data-testid="ask-step" onKeyDown={onKeyDown}>
      <form onSubmit={(e) => void submit(e)} className="flex items-center gap-2">
        <label htmlFor={fieldId} className="sr-only">{t('cook.ask.label')}</label>
        <Input
          id={fieldId}
          ref={field}
          autoFocus
          autoComplete="off"
          enterKeyHint="send"
          className="h-9"
          value={question}
          maxLength={ASK_QUESTION_MAX}
          readOnly={pending}
          placeholder={t('cook.ask.placeholder')}
          onChange={(e) => setQuestion(e.target.value)}
        />
        <Button type="submit" className="h-9" disabled={pending || !canAsk(question)}>
          {pending && <Loader2 className="size-4 animate-spin" aria-hidden="true" />}{t('cook.ask.send')}
        </Button>
        <Button type="button" variant="ghost" size="icon" onClick={close} aria-label={t('cook.ask.close')} data-testid="ask-step-close"><X /></Button>
      </form>
      <div role="status" aria-live="polite" className="empty:hidden">
        {pending && <p className="text-sm text-muted-foreground">{t('cook.ask.thinking')}</p>}
        {answer && <p className="selectable text-base leading-relaxed" dir="auto" data-testid="ask-step-answer">{answer}</p>}
        {failureText && <p className="text-sm text-destructive" data-testid="ask-step-error">{failureText}</p>}
      </div>
      {answer && <p className="text-xs text-muted-foreground">{t('cook.ask.disclaimer')}</p>}
    </section>
  )
}
