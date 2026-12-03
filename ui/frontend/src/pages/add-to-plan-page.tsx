import { useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { useParams, useSearchParams } from 'react-router-dom'
import { Loader2 } from 'lucide-react'
import { toast } from 'sonner'

import { kitchen, SLOTS, type Recipe, type Slot } from '@/lib/kitchen'
import { toISODate } from '@/lib/kitchen-format'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { errorText } from '@/components/kitchen/bits'
import { FormFooter, RouteDialog } from '@/components/route-dialog'

function AddToPlanForm({ recipeId, recipeName, defaultServings, onDone }: {
  recipeId: string
  recipeName: string
  defaultServings: number | null
  onDone: () => void
}) {
  const { t } = useTranslation()
  const qc = useQueryClient()
  const [date, setDate] = useState(toISODate(new Date()))
  const [slot, setSlot] = useState<Slot>('dinner')
  const [servings, setServings] = useState(defaultServings ? String(defaultServings) : '')
  const [busy, setBusy] = useState(false)

  const save = async () => {
    setBusy(true)
    try {
      await kitchen.addPlanEntry({ date, slot, recipe_id: recipeId, servings: Number(servings) || null })
      void qc.invalidateQueries({ queryKey: ['kitchen', 'plan'] })
      toast.success(t('plan.added', { name: recipeName }))
      onDone()
    } catch (err) {
      toast.error(errorText(err))
    } finally {
      setBusy(false)
    }
  }

  return (
    <>
      <p className="text-sm text-muted-foreground" dir="auto">{recipeName}</p>
      <div className="grid grid-cols-2 gap-3">
        <div className="grid gap-1.5">
          <Label htmlFor="plan-date">{t('plan.date')}</Label>
          <Input id="plan-date" type="date" value={date} onChange={(e) => setDate(e.target.value)} />
        </div>
        <div className="grid gap-1.5">
          <Label>{t('plan.slot')}</Label>
          <Select value={slot} onValueChange={(v) => setSlot(v as Slot)}>
            <SelectTrigger className="w-full"><SelectValue /></SelectTrigger>
            <SelectContent>
              {SLOTS.map((s) => <SelectItem key={s} value={s}>{t(`plan.slots.${s}`)}</SelectItem>)}
            </SelectContent>
          </Select>
        </div>
        <div className="col-span-2 grid gap-1.5">
          <Label htmlFor="plan-serv">{t('plan.servings')}</Label>
          <Input id="plan-serv" inputMode="decimal" value={servings} onChange={(e) => setServings(e.target.value)} />
        </div>
      </div>
      <FormFooter>
        <Button variant="outline" onClick={onDone} disabled={busy}>{t('common.cancel')}</Button>
        <Button onClick={save} disabled={busy || !date}>{busy && <Loader2 className="size-4 animate-spin" />}{t('common.add')}</Button>
      </FormFooter>
    </>
  )
}

/** /library/:recipeId/plan?servings=N, a modal route. */
export function AddToPlanPage() {
  const { recipeId = '' } = useParams()
  const [params] = useSearchParams()
  const { t } = useTranslation()
  const qc = useQueryClient()
  const { data: recipe, error } = useQuery({
    queryKey: ['kitchen', 'recipe', recipeId, null, 'original'],
    queryFn: () => kitchen.getRecipe(recipeId, { servings: null, units: 'original' }),
    // Any cached view of the recipe has the right name, so the dialog opens without a spinner.
    placeholderData: () => qc.getQueriesData<Recipe>({ queryKey: ['kitchen', 'recipe', recipeId] }).find(([, data]) => data)?.[1],
  })

  return (
    <RouteDialog title={t('plan.addTitle')}>
      {(close) =>
        // A failed refetch keeps the data, so it must not replace a half-filled form.
        !recipe ? (error ? <p className="text-sm text-destructive">{errorText(error)}</p> : <Loader2 className="size-5 animate-spin text-muted-foreground" />)
        : (
          <AddToPlanForm
            recipeId={recipe.id}
            recipeName={recipe.name}
            defaultServings={Number(params.get('servings')) || recipe.base_servings}
            onDone={close}
          />
        )}
    </RouteDialog>
  )
}
