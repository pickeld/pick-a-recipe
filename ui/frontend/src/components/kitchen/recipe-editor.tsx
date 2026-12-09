import { useState, type FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { Loader2 } from 'lucide-react'

import type { Recipe, RecipePatch, SchemaRecipe } from '@/lib/kitchen'
import { isoToMinutes, minutesToIso, withEditedYield } from '@/lib/kitchen-format'
import {
  ingredientInputs, ingredientLine, ingredientRows, ingredientText, rowsToText, schemaIngredients, schemaSteps,
  stepInputs, textToRows,
} from '@/lib/section-text'
import { stepsFrom } from '@/lib/step-sections'
import { isNativeApp } from '@/lib/native/app-mode'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Textarea } from '@/components/ui/textarea'
import { ChipsInput, errorText } from '@/components/kitchen/bits'
import { FormFooter } from '@/components/route-dialog'

export interface EditorValues {
  name: string
  description: string
  servings: string
  prep: string
  cook: string
  total: string
  source_url: string
  tags: string[]
  ingredients: string
  steps: string
}

export const EMPTY_EDITOR: EditorValues = {
  name: '', description: '', servings: '4', prep: '', cook: '', total: '', source_url: '', tags: [], ingredients: '', steps: '',
}

const minutes = (iso: string | undefined) => {
  const m = isoToMinutes(iso)
  return m ? String(m) : ''
}

export function valuesFromRecipe(r: Recipe): EditorValues {
  return {
    name: r.name,
    description: r.description,
    servings: r.base_servings ? String(r.base_servings) : '',
    prep: minutes(r.prep_time),
    cook: minutes(r.cook_time),
    total: minutes(r.total_time),
    source_url: r.source_url,
    tags: r.tags,
    ingredients: ingredientText(r.ingredients.map((i) => ({ text: i.raw, section: i.section }))),
    steps: rowsToText(r.steps),
  }
}

export function valuesFromSchema(s: SchemaRecipe): EditorValues {
  const ingredients = s.recipeIngredients?.length
    ? ingredientText(s.recipeIngredients.map((i) => ({ text: ingredientLine(i), section: i.section })))
    : (s.recipeIngredient ?? []).join('\n')
  const servings = /\d+(?:[.,]\d+)?/.exec(String(s.recipeYield ?? ''))?.[0] ?? ''
  const keywords = s.keywords
  const tags = Array.isArray(keywords) ? keywords.map(String) : typeof keywords === 'string' ? keywords.split(',').map((k) => k.trim()).filter(Boolean) : []
  return {
    name: s.name ?? '',
    description: s.description ?? '',
    servings,
    prep: minutes(s.prepTime as string | undefined),
    cook: minutes(s.cookTime as string | undefined),
    total: minutes(s.totalTime as string | undefined),
    source_url: typeof s.url === 'string' ? s.url : '',
    tags,
    ingredients,
    steps: rowsToText(stepsFrom(s.recipeInstructions)),
  }
}

export function valuesToPatch(v: EditorValues): RecipePatch & { servings: number | null } {
  const servings = Number(v.servings.replace(',', '.'))
  return {
    name: v.name.trim(),
    description: v.description.trim(),
    servings: Number.isFinite(servings) && servings > 0 ? servings : null,
    prep_time: minutesToIso(Number(v.prep) || 0),
    cook_time: minutesToIso(Number(v.cook) || 0),
    total_time: minutesToIso(Number(v.total) || (Number(v.prep) || 0) + (Number(v.cook) || 0)),
    source_url: v.source_url.trim(),
    tags: v.tags,
    ingredients: ingredientInputs(v.ingredients),
    steps: stepInputs(v.steps),
  }
}

/**
 * The editor values over ``base`` (the draft the editor opened). The server
 * prefers structured recipeIngredients, so base's structured rows are kept for
 * every line whose text and section are unchanged; only edited lines are re-parsed.
 */
export function valuesToSchema(v: EditorValues, base: SchemaRecipe = { name: '' }): SchemaRecipe {
  const p = valuesToPatch(v)
  return {
    ...withEditedYield(base, valuesFromSchema(base).servings, v.servings, p.servings),
    name: p.name ?? '',
    description: p.description,
    prepTime: p.prep_time,
    cookTime: p.cook_time,
    totalTime: p.total_time,
    url: p.source_url,
    keywords: p.tags,
    recipeIngredient: ingredientRows(v.ingredients).map((r) => r.text),
    recipeIngredients: schemaIngredients(v.ingredients, base.recipeIngredients),
    recipeInstructions: schemaSteps(v.steps),
  }
}

export function RecipeEditor({
  open, onOpenChange, title, description, initial, submitLabel, onSubmit,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
  title: string
  description?: string
  initial: EditorValues
  submitLabel?: string
  onSubmit: (values: EditorValues) => Promise<unknown>
}) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[90svh] overflow-y-auto sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle>{title}</DialogTitle>
          {description && <DialogDescription>{description}</DialogDescription>}
        </DialogHeader>
        <RecipeEditorForm
          initial={initial}
          submitLabel={submitLabel}
          onCancel={() => onOpenChange(false)}
          onSubmit={async (values) => {
            await onSubmit(values)
            onOpenChange(false)
          }}
        />
      </DialogContent>
    </Dialog>
  )
}

/** The editor's fields and actions. They start from `initial` when mounted; a later `initial` is ignored. */
export function RecipeEditorForm({ initial, submitLabel, onSubmit, onCancel }: {
  initial: EditorValues
  submitLabel?: string
  onSubmit: (values: EditorValues) => Promise<unknown>
  onCancel: () => void
}) {
  const { t } = useTranslation()
  const [values, setValues] = useState(initial)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  const set = <K extends keyof EditorValues>(key: K, value: EditorValues[K]) => setValues((v) => ({ ...v, [key]: value }))

  const submit = async (e: FormEvent) => {
    e.preventDefault()
    if (!values.name.trim()) {
      setError(t('editor.nameRequired'))
      return
    }
    if (!ingredientRows(values.ingredients).length && !textToRows(values.steps).length) {
      setError(t('editor.contentRequired'))
      return
    }
    setBusy(true)
    setError('')
    try {
      await onSubmit(values)
    } catch (err) {
      setError(errorText(err))
    } finally {
      setBusy(false)
    }
  }

  return (
    <form onSubmit={submit} className="grid gap-4">
      <div className="grid gap-1.5">
        <Label htmlFor="ed-name">{t('editor.name')}</Label>
        <Input id="ed-name" dir="auto" value={values.name} onChange={(e) => set('name', e.target.value)} autoFocus={!isNativeApp()} />
      </div>
      <div className="grid gap-1.5">
        <Label htmlFor="ed-desc">{t('editor.description')}</Label>
        <Textarea id="ed-desc" dir="auto" rows={2} value={values.description} onChange={(e) => set('description', e.target.value)} />
      </div>
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
        <div className="grid gap-1.5">
          <Label htmlFor="ed-serv">{t('editor.servings')}</Label>
          <Input id="ed-serv" inputMode="decimal" value={values.servings} onChange={(e) => set('servings', e.target.value)} />
        </div>
        {(['prep', 'cook', 'total'] as const).map((k) => (
          <div key={k} className="grid gap-1.5">
            <Label htmlFor={`ed-${k}`}>{t(`editor.${k}`)}</Label>
            <Input id={`ed-${k}`} inputMode="numeric" placeholder={t('editor.minutes')} value={values[k]} onChange={(e) => set(k, e.target.value.replace(/\D/g, ''))} />
          </div>
        ))}
      </div>
      <div className="grid gap-1.5">
        <Label htmlFor="ed-tags">{t('editor.tags')}</Label>
        <ChipsInput id="ed-tags" value={values.tags} onChange={(v) => set('tags', v)} placeholder={t('editor.tagsHint')} />
      </div>
      <div className="grid gap-1.5">
        <Label htmlFor="ed-ing">{t('editor.ingredients')}</Label>
        <Textarea id="ed-ing" dir="auto" rows={8} value={values.ingredients} onChange={(e) => set('ingredients', e.target.value)} placeholder={t('editor.ingredientsHint')} />
      </div>
      <div className="grid gap-1.5">
        <Label htmlFor="ed-steps">{t('editor.steps')}</Label>
        <Textarea id="ed-steps" dir="auto" rows={8} value={values.steps} onChange={(e) => set('steps', e.target.value)} placeholder={t('editor.stepsHint')} />
      </div>
      <div className="grid gap-1.5">
        <Label htmlFor="ed-url">{t('editor.source')}</Label>
        <Input id="ed-url" dir="ltr" type="url" inputMode="url" autoCapitalize="off" autoCorrect="off" spellCheck={false} value={values.source_url} onChange={(e) => set('source_url', e.target.value)} placeholder="https://" />
      </div>
      {error && <p className="text-sm text-destructive">{error}</p>}
      <FormFooter>
        <Button type="button" variant="outline" onClick={onCancel} disabled={busy}>{t('common.cancel')}</Button>
        <Button type="submit" disabled={busy}>
          {busy && <Loader2 className="size-4 animate-spin" />}
          {submitLabel ?? t('common.save')}
        </Button>
      </FormFooter>
    </form>
  )
}
