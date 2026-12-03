import { useMemo } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { useParams } from 'react-router-dom'
import { Loader2 } from 'lucide-react'
import { toast } from 'sonner'

import { kitchen } from '@/lib/kitchen'
import { errorText } from '@/components/kitchen/bits'
import { RecipeEditorForm, valuesFromRecipe, valuesToPatch } from '@/components/kitchen/recipe-editor'
import { RouteDialog } from '@/components/route-dialog'

/** /library/:recipeId/edit, a modal route. It edits the stored recipe, never a scaled or converted view. */
export function RecipeEditPage() {
  const { recipeId = '' } = useParams()
  const { t } = useTranslation()
  const qc = useQueryClient()
  const { data: recipe, error } = useQuery({
    queryKey: ['kitchen', 'recipe', recipeId, null, 'original'],
    queryFn: () => kitchen.getRecipe(recipeId, { servings: null, units: 'original' }),
  })
  const initial = useMemo(() => (recipe ? valuesFromRecipe(recipe) : null), [recipe])

  return (
    <RouteDialog title={t('editor.editTitle')} className="max-h-[90svh] overflow-y-auto sm:max-w-2xl">
      {(close) =>
        // A failed refetch keeps the data, so it must not replace a form with unsaved edits.
        !initial ? (error ? <p className="text-sm text-destructive">{errorText(error)}</p> : <Loader2 className="size-5 animate-spin text-muted-foreground" />)
        : (
          <RecipeEditorForm
            initial={initial}
            onCancel={close}
            onSubmit={async (values) => {
              await kitchen.updateRecipe(recipeId, valuesToPatch(values))
              void qc.invalidateQueries({ queryKey: ['kitchen', 'recipe', recipeId] })
              void qc.invalidateQueries({ queryKey: ['kitchen', 'recipes'] })
              toast.success(t('common.saved'))
              close()
            }}
          />
        )}
    </RouteDialog>
  )
}
