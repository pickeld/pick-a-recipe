import { useEffect, useRef, useState, type FormEvent } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { ArrowRight, ChefHat, Check, Library, RotateCcw, Send, X } from 'lucide-react'
import { toast } from 'sonner'

import { askFailure, askLanguage } from '@/lib/ask-step'
import { kitchen, type Ingredient } from '@/lib/kitchen'
import {
  CHAT_MESSAGE_MAX, applySwap, canSend, chatHistory, cleanMessage, ingredientLine, proposalLine, undoRows, type SwapProposal,
} from '@/lib/recipe-chat'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { Textarea } from '@/components/ui/textarea'
import { errorText } from '@/components/kitchen/bits'

interface Proposal { swap: SwapProposal; oldFood: string; oldLine: string; applied: boolean }
type Turn = { role: 'user'; text: string } | { role: 'assistant'; reply: string; proposals: Proposal[] }

const NONE: Turn[] = []
const STARTERS = ['replace', 'vegetarian', 'pairing', 'ahead'] as const

/** Sous Chef about one recipe: questions, and ingredient swaps the user applies one by one, with Undo. */
export function SousChefRecipeChat({ recipeId, open, onClose, onLibrary }: {
  recipeId: string
  open: boolean
  onClose: () => void
  onLibrary: () => void
}) {
  const { t, i18n } = useTranslation()
  const qc = useQueryClient()
  // The stored recipe, not a scaled or converted view: what a proposal and an Undo are written against.
  const recipeKey = ['kitchen', 'recipe', recipeId, null, 'original']
  const { data: recipe } = useQuery({
    queryKey: recipeKey,
    queryFn: () => kitchen.getRecipe(recipeId, { servings: null, units: 'original' }),
  })
  // One conversation per recipe, kept while the bubble stays mounted.
  const [convos, setConvos] = useState<Record<string, Turn[]>>({})
  const [message, setMessage] = useState('')
  const [busy, setBusy] = useState(false)
  const endRef = useRef<HTMLDivElement>(null)
  const inputRef = useRef<HTMLTextAreaElement>(null)
  const turns = convos[recipeId] ?? NONE
  const setTurns = (id: string, fn: (prev: Turn[]) => Turn[]) => setConvos((c) => ({ ...c, [id]: fn(c[id] ?? []) }))

  useEffect(() => {
    const still = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
    endRef.current?.scrollIntoView({ behavior: still ? 'auto' : 'smooth', block: 'end' })
  }, [turns, busy])
  useEffect(() => {
    if (open) inputRef.current?.focus()
  }, [open, recipeId])

  const ask = async (raw: string) => {
    const text = cleanMessage(raw)
    if (busy || !canSend(text)) return
    const id = recipeId
    const history = chatHistory((convos[id] ?? []).map((tu) => (tu.role === 'user' ? tu : { role: 'assistant' as const, reply: tu.reply })))
    setBusy(true)
    setMessage('')
    setTurns(id, (prev) => [...prev, { role: 'user', text }])
    try {
      const result = await kitchen.chatRecipe(id, { message: text, history, lang: askLanguage(i18n.language) })
      const ingredients = recipe?.ingredients ?? []
      const proposals = result.proposals.flatMap((swap): Proposal[] => {
        const old = ingredients[swap.ingredient_position]
        return old ? [{ swap, oldFood: old.food, oldLine: ingredientLine(old), applied: false }] : []
      })
      setTurns(id, (prev) => [...prev, { role: 'assistant', reply: result.reply, proposals }])
    } catch (err) {
      const failure = askFailure(err)
      toast.error(failure === 'unavailable' ? t('souschef.unavailable') : failure === 'busy' ? t('souschef.recipe.busy') : errorText(err))
    } finally {
      setBusy(false)
    }
  }

  const patch = async (rows: Parameters<typeof kitchen.updateRecipe>[1]['ingredients']) => {
    await kitchen.updateRecipe(recipeId, { ingredients: rows })
    void qc.invalidateQueries({ queryKey: ['kitchen', 'recipe', recipeId] })
    void qc.invalidateQueries({ queryKey: ['kitchen', 'recipes'] })
  }

  const apply = async (turnIndex: number, proposalIndex: number) => {
    const turn = turns[turnIndex]
    if (turn?.role !== 'assistant') return
    const proposal = turn.proposals[proposalIndex]
    try {
      // The newest stored list, so a swap never overwrites an edit made since the card was shown.
      const before: Ingredient[] = (await kitchen.getRecipe(recipeId, { servings: null, units: 'original' })).ingredients
      const rows = applySwap(before, proposal.swap, proposal.oldFood)
      if (!rows) {
        toast.error(t('souschef.recipe.changed'))
        return
      }
      await patch(rows)
      const id = recipeId
      const mark = (applied: boolean) => setTurns(id, (prev) => prev.map((tu, i) => (i === turnIndex && tu.role === 'assistant'
        ? { ...tu, proposals: tu.proposals.map((p, j) => (j === proposalIndex ? { ...p, applied } : p)) }
        : tu)))
      mark(true)
      toast.success(t('souschef.recipe.applied', { old: proposal.oldFood, food: proposal.swap.new_food }), {
        action: {
          label: t('souschef.recipe.undo'),
          onClick: () => {
            patch(undoRows(before)).then(() => mark(false), (err) => toast.error(errorText(err)))
          },
        },
      })
    } catch (err) {
      toast.error(errorText(err))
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
          aria-label={t('souschef.newChat')} title={t('souschef.newChat')} onClick={() => setTurns(recipeId, () => [])}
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
                <Button key={key} size="sm" variant="outline" disabled={!recipe} onClick={() => void ask(t(`souschef.recipe.starters.${key}`))}>
                  {t(`souschef.recipe.starters.${key}`)}
                </Button>
              ))}
            </div>
          </div>
        )}
        {turns.map((tu, i) => (tu.role === 'user' ? (
          <div key={i} className="flex justify-end">
            <p className="max-w-[85%] rounded-2xl bg-primary px-3 py-2 text-sm text-primary-foreground" dir="auto">{tu.text}</p>
          </div>
        ) : (
          <div key={i} className="grid gap-2">
            <div className="flex gap-2">
              <ChefHat className="mt-0.5 size-5 shrink-0 text-primary" />
              <p className="whitespace-pre-line text-sm" dir="auto" data-testid="souschef-reply">{tu.reply}</p>
            </div>
            {tu.proposals.map((p, j) => (
              <Card key={j} className="gap-2 p-3" data-testid="souschef-proposal">
                <p className="flex flex-wrap items-center gap-x-2 text-sm" dir="auto">
                  <span className="text-muted-foreground line-through">{p.oldLine}</span>
                  <ArrowRight className="size-3.5 shrink-0 rtl:-scale-x-100" aria-hidden />
                  <span className="font-medium">{proposalLine(p.swap)}</span>
                </p>
                {p.swap.why && <p className="text-xs text-muted-foreground" dir="auto">{p.swap.why}</p>}
                <Button size="sm" variant={p.applied ? 'secondary' : 'default'} disabled={p.applied} className="justify-self-start" onClick={() => void apply(i, j)}>
                  {p.applied ? <><Check className="size-4" />{t('souschef.recipe.done')}</> : t('souschef.recipe.apply')}
                </Button>
              </Card>
            ))}
          </div>
        )))}
        {busy && <p className="animate-pulse text-sm text-muted-foreground">{t('souschef.thinking')}</p>}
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
          dir="auto"
        />
        <Button type="submit" size="icon" disabled={busy || !canSend(message)} aria-label={t('souschef.send')}><Send className="rtl:-scale-x-100" /></Button>
      </form>
    </>
  )
}
