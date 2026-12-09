import { useEffect, useRef, useState, useSyncExternalStore, type FormEvent } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { ArrowRight, ChefHat, Check, Library, Loader2, RotateCcw, Send, X } from 'lucide-react'
import { toast } from 'sonner'

import { askLanguage } from '@/lib/ask-step'
import { kitchen, type Recipe } from '@/lib/kitchen'
import {
  CHAT_MESSAGE_MAX, canSend, chatFailure, chatHistory, cleanMessage, differsFromStored, ingredientLine, swapBody, undoFailure,
  type SwapProposal,
} from '@/lib/recipe-chat'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { Textarea } from '@/components/ui/textarea'
import { errorText } from '@/components/kitchen/bits'

type Status = 'idle' | 'pending' | 'applied' | 'stale'
interface Proposal { swap: SwapProposal; status: Status }
type Turn = { role: 'user'; text: string } | { role: 'assistant'; reply: string; proposals: Proposal[] }

const NONE: Turn[] = []
const STARTERS = ['replace', 'vegetarian', 'pairing', 'ahead'] as const

/** Sous Chef about one recipe: questions, and ingredient swaps the user applies one by one, with Undo. */
export function SousChefRecipeChat({ recipeId: routeId, open, onClose, onLibrary }: {
  recipeId: string
  open: boolean
  onClose: () => void
  onLibrary: () => void
}) {
  const { t, i18n } = useTranslation()
  const qc = useQueryClient()
  // The stored recipe, not a scaled or converted view: what a proposal is written against. The route may
  // name it by slug; every request below uses its id.
  const { data: recipe } = useQuery({
    queryKey: ['kitchen', 'recipe', routeId, null, 'original'],
    queryFn: () => kitchen.getRecipe(routeId, { servings: null, units: 'original' }),
  })
  const id = recipe?.id ?? null
  // Whether the page behind the bubble shows other amounts than the stored ones.
  const shownDiffers = useSyncExternalStore(
    (notify) => qc.getQueryCache().subscribe(notify),
    () => qc.getQueryCache().findAll({ queryKey: ['kitchen', 'recipe', routeId], type: 'active' })
      .some((q) => (q.queryKey[3] !== null || q.queryKey[4] !== 'original') && differsFromStored(q.state.data as Recipe | undefined)),
  )
  // One conversation and one draft per recipe, kept while the bubble stays mounted.
  const [convos, setConvos] = useState<Record<string, Turn[]>>({})
  const [drafts, setDrafts] = useState<Record<string, string>>({})
  const [busy, setBusy] = useState(false)
  const endRef = useRef<HTMLDivElement>(null)
  const inputRef = useRef<HTMLTextAreaElement>(null)
  const turns = (id && convos[id]) || NONE
  const message = (id && drafts[id]) || ''
  const setTurns = (key: string, fn: (prev: Turn[]) => Turn[]) => setConvos((c) => ({ ...c, [key]: fn(c[key] ?? []) }))
  const setMessage = (text: string) => id && setDrafts((d) => ({ ...d, [id]: text }))
  const basis = recipe && shownDiffers
    ? recipe.base_servings ? t('souschef.recipe.basis', { count: recipe.base_servings }) : t('souschef.recipe.basisPlain')
    : null

  useEffect(() => {
    const still = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
    endRef.current?.scrollIntoView({ behavior: still ? 'auto' : 'smooth', block: 'end' })
  }, [turns, busy])
  useEffect(() => {
    if (open) inputRef.current?.focus()
  }, [open, id])

  const ask = async (raw: string) => {
    const text = cleanMessage(raw)
    if (!id || busy || !canSend(text)) return
    const history = chatHistory((convos[id] ?? []).map((tu) => (tu.role === 'user' ? tu : { role: 'assistant' as const, reply: tu.reply })))
    setBusy(true)
    setDrafts((d) => ({ ...d, [id]: '' }))
    setTurns(id, (prev) => [...prev, { role: 'user', text }])
    try {
      const result = await kitchen.chatRecipe(id, { message: text, history, lang: askLanguage(i18n.language) })
      setTurns(id, (prev) => [...prev, { role: 'assistant', reply: result.reply, proposals: result.proposals.map((swap) => ({ swap, status: 'idle' })) }])
    } catch (err) {
      const failure = chatFailure(err)
      toast.error(failure === 'unavailable' ? t('souschef.unavailable')
        : failure === 'busy' ? t('souschef.recipe.busy')
          : failure === 'error' ? errorText(err) : t('souschef.recipe.transient'))
    } finally {
      setBusy(false)
    }
  }

  const refresh = () => {
    void qc.invalidateQueries({ queryKey: ['kitchen', 'recipe', routeId] })
    void qc.invalidateQueries({ queryKey: ['kitchen', 'recipes'] })
  }

  const mark = (key: string, turnIndex: number, proposalIndex: number, status: Status) =>
    setTurns(key, (prev) => prev.map((tu, i) => (i === turnIndex && tu.role === 'assistant'
      ? { ...tu, proposals: tu.proposals.map((p, j) => (j === proposalIndex ? { ...p, status } : p)) }
      : tu)))

  const apply = async (turnIndex: number, proposalIndex: number) => {
    const key = id
    const turn = key ? convos[key]?.[turnIndex] : undefined
    const proposal = turn?.role === 'assistant' ? turn.proposals[proposalIndex] : undefined
    if (!key || !proposal || proposal.status !== 'idle') return
    mark(key, turnIndex, proposalIndex, 'pending')
    try {
      const result = await kitchen.swapIngredient(key, proposal.swap.ingredient_id, swapBody(proposal.swap))
      refresh()
      mark(key, turnIndex, proposalIndex, 'applied')
      toast.success(t('souschef.recipe.applied', { old: proposal.swap.source.food, food: proposal.swap.replacement.food }), {
        action: {
          label: t('souschef.recipe.undo'),
          onClick: () => {
            kitchen.undoSwap(key, proposal.swap.ingredient_id, result.undo_token).then(
              () => {
                refresh()
                mark(key, turnIndex, proposalIndex, 'idle')
              },
              (err) => {
                const why = undoFailure(err)
                toast.error(why === 'changed' ? t('souschef.recipe.undoChanged')
                  : why === 'expired' ? t('souschef.recipe.undoExpired') : errorText(err))
                refresh()
              },
            )
          },
        },
      })
    } catch (err) {
      if (chatFailure(err) === 'conflict') {
        mark(key, turnIndex, proposalIndex, 'stale')
        toast.error(t('souschef.recipe.conflict'))
        refresh()
      } else {
        mark(key, turnIndex, proposalIndex, 'idle')
        toast.error(errorText(err))
      }
    }
  }

  const submit = (e: FormEvent) => {
    e.preventDefault()
    void ask(message)
  }

  return (
    <>
      <header className="flex items-center gap-2 border-b px-3 py-2">
        <div className="flex size-8 shrink-0 items-center justify-center rounded-full bg-primary text-primary-foreground">
          <ChefHat className="size-4" />
        </div>
        <div className="min-w-0 flex-1">
          <p className="text-sm font-semibold leading-tight">{t('nav.souschef')}</p>
          <p className="truncate text-xs text-muted-foreground" dir="auto" data-testid="souschef-about">
            {t('souschef.recipe.about', { name: recipe?.name ?? '…' })}
          </p>
        </div>
        <Button variant="ghost" size="icon" className="size-8" aria-label={t('souschef.recipe.toLibrary')} title={t('souschef.recipe.toLibrary')} onClick={onLibrary}>
          <Library className="size-4" />
        </Button>
        <Button
          variant="ghost" size="icon" className="size-8" disabled={!turns.length || busy}
          aria-label={t('souschef.newChat')} title={t('souschef.newChat')} onClick={() => id && setTurns(id, () => [])}
        >
          <RotateCcw className="size-4" />
        </Button>
        <Button variant="ghost" size="icon" className="size-8" aria-label={t('souschef.close')} title={t('souschef.close')} onClick={onClose}>
          <X className="size-4" />
        </Button>
      </header>

      <div className="flex-1 space-y-4 overflow-y-auto p-4">
        {!turns.length && !busy && (
          <div className="flex h-full flex-col items-center justify-center gap-3 py-8 text-center text-muted-foreground">
            <ChefHat className="size-10" />
            <p className="max-w-xs text-sm">{t('souschef.recipe.intro')}</p>
            <div className="flex flex-wrap justify-center gap-2">
              {STARTERS.map((key) => (
                <Button key={key} size="sm" variant="outline" disabled={!recipe || busy} onClick={() => void ask(t(`souschef.recipe.starters.${key}`))}>
                  {t(`souschef.recipe.starters.${key}`)}
                </Button>
              ))}
            </div>
          </div>
        )}
        <div aria-live="polite" className="space-y-4" data-testid="souschef-log">
          {turns.map((tu, i) => (tu.role === 'user' ? (
            <div key={i} className="flex justify-end">
              <p className="max-w-[85%] rounded-2xl bg-primary px-3 py-2 text-sm text-primary-foreground" dir="auto">{tu.text}</p>
            </div>
          ) : (
            <div key={i} className="grid gap-2">
              <div className="flex gap-2">
                <ChefHat className="mt-0.5 size-5 shrink-0 text-primary" />
                <div className="grid gap-1">
                  <p className="whitespace-pre-line text-sm" dir="auto" data-testid="souschef-reply">{tu.reply}</p>
                  {basis && <p className="text-xs text-muted-foreground" data-testid="souschef-basis">{basis}</p>}
                </div>
              </div>
              {tu.proposals.map((p, j) => (
                <Card key={j} className="gap-2 p-3" data-testid="souschef-proposal">
                  {p.swap.source.section && (
                    <p className="text-xs font-medium text-muted-foreground" dir="auto" data-testid="souschef-proposal-section">
                      {t('souschef.recipe.section', { section: p.swap.source.section })}
                    </p>
                  )}
                  <p className="flex flex-wrap items-center gap-x-2 text-sm" dir="auto">
                    <span className="text-muted-foreground line-through">{ingredientLine(p.swap.source)}</span>
                    <ArrowRight className="size-3.5 shrink-0 rtl:-scale-x-100" aria-hidden />
                    <span className="font-medium">{ingredientLine(p.swap.replacement)}</span>
                  </p>
                  {p.swap.why && <p className="text-xs text-muted-foreground" dir="auto">{p.swap.why}</p>}
                  {p.status !== 'applied' && <p className="text-xs text-muted-foreground">{t('souschef.recipe.note')}</p>}
                  <Button
                    size="sm" variant={p.status === 'applied' ? 'secondary' : 'default'} disabled={p.status !== 'idle'} className="justify-self-start"
                    aria-label={p.status !== 'idle' ? undefined : p.swap.source.section
                      ? t('souschef.recipe.applyFoodIn', { old: p.swap.source.food, food: p.swap.replacement.food, section: p.swap.source.section })
                      : t('souschef.recipe.applyFood', { old: p.swap.source.food, food: p.swap.replacement.food })}
                    onClick={() => void apply(i, j)}
                  >
                    {p.status === 'applied' ? <><Check className="size-4" />{t('souschef.recipe.done')}</>
                      : p.status === 'pending' ? <><Loader2 className="size-4 animate-spin" />{t('souschef.recipe.applying')}</>
                        : p.status === 'stale' ? t('souschef.recipe.stale') : t('souschef.recipe.apply')}
                  </Button>
                </Card>
              ))}
            </div>
          )))}
        </div>
        {busy && <p role="status" className="animate-pulse text-sm text-muted-foreground">{t('souschef.thinking')}</p>}
        <div ref={endRef} />
      </div>

      <form onSubmit={submit} className="flex items-end gap-2 border-t p-3">
        <Textarea
          ref={inputRef}
          value={message}
          maxLength={CHAT_MESSAGE_MAX}
          onChange={(e) => setMessage(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && !e.shiftKey) {
              e.preventDefault()
              e.currentTarget.form?.requestSubmit()
            }
          }}
          rows={1}
          className="max-h-32 min-h-10 resize-none"
          placeholder={t('souschef.recipe.placeholder')}
          aria-label={t('souschef.recipe.placeholder')}
          disabled={!recipe}
          dir="auto"
        />
        <Button type="submit" size="icon" disabled={busy || !canSend(message)} aria-label={t('souschef.send')}><Send className="rtl:-scale-x-100" /></Button>
      </form>
    </>
  )
}
