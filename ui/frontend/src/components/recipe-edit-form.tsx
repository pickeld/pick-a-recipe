import { useTranslation } from 'react-i18next'
import { useState } from 'react'
import { PlusIcon, Trash2Icon } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Textarea } from '@/components/ui/textarea'
import { Separator } from '@/components/ui/separator'
import {
  addGroup, addRow, groupRows, idsFromSections, reconcileIds, removeRow, renameGroup, showsHeading, type Grouped,
} from '@/lib/section-groups'
import { emitSteps, stepsFrom, type StepRow } from '@/lib/step-sections'
import type {
  RecipeData,
  StructuredIngredient,
} from '@/types'

function emptyStep(): StepRow {
  return { text: '', section: '' }
}

function stepRows(recipe: RecipeData): StepRow[] {
  const rows = stepsFrom(recipe.recipeInstructions)
  return rows.length > 0 ? rows : [emptyStep()]
}

function emptyIngredient(): StructuredIngredient {
  return { food: '', quantity: '', unit: '', notes: '', raw: '', section: '' }
}

function ingredientsFrom(recipe: RecipeData): StructuredIngredient[] {
  const items = recipe.recipeIngredients ?? []
  if (items.length > 0) {
    return items.map((ing) => ({
      food: ing.food ?? '',
      quantity: ing.quantity ?? '',
      unit: ing.unit ?? '',
      notes: ing.notes ?? '',
      raw: ing.raw ?? '',
      section: ing.section ?? '',
    }))
  }
  const flat = recipe.recipeIngredient ?? []
  if (flat.length > 0) {
    return flat.map((line) => ({
      food: line,
      quantity: '',
      unit: '',
      notes: '',
      raw: line,
      section: '',
    }))
  }
  return [emptyIngredient()]
}

function nutritionChips(recipe: RecipeData): { label: string; value: string }[] {
  const nutrition = recipe.nutrition
  if (!nutrition) return []
  const chips: { label: string; value: string }[] = []
  if (nutrition.calories) chips.push({ label: 'Calories', value: nutrition.calories })
  if (nutrition.proteinContent) chips.push({ label: 'Protein', value: nutrition.proteinContent })
  if (nutrition.fatContent) chips.push({ label: 'Fat', value: nutrition.fatContent })
  if (nutrition.carbohydrateContent) chips.push({ label: 'Carbs', value: nutrition.carbohydrateContent })
  if (nutrition.fiberContent) chips.push({ label: 'Fiber', value: nutrition.fiberContent })
  if (nutrition.sugarContent) chips.push({ label: 'Sugar', value: nutrition.sugarContent })
  if (nutrition.sodiumContent) chips.push({ label: 'Sodium', value: nutrition.sodiumContent })
  return chips
}

function emitRecipe(
  recipe: RecipeData,
  name: string,
  description: string,
  recipeYield: string,
  ingredients: StructuredIngredient[],
  steps: StepRow[],
): RecipeData {
  // Rows go out as typed, empty ones too: the form is controlled, so trimming
  // or dropping here would eat a trailing space or a just-added row. The server
  // trims and drops empty rows when the recipe is confirmed.
  return {
    ...recipe,
    name,
    description,
    recipeYield,
    recipeIngredients: ingredients,
    recipeInstructions: emitSteps(steps),
  }
}

interface RecipeEditFormProps {
  recipe: RecipeData
  onChange: (recipe: RecipeData) => void
}

export function RecipeEditForm({ recipe, onChange }: RecipeEditFormProps) {
  const { t } = useTranslation()
  const name = recipe.name ?? ''
  const description = recipe.description ?? ''
  const recipeYield = recipe.recipeYield ?? ''
  const ingredients = ingredientsFrom(recipe)
  const steps = stepRows(recipe)
  const chips = nutritionChips(recipe)

  // Group ids per row: local only, so a heading being edited keeps its group.
  const [ingredientIdState, setIngredientIds] = useState(() => idsFromSections(ingredients))
  const [stepIdState, setStepIds] = useState(() => idsFromSections(steps))
  const ingredientIds = reconcileIds(ingredients, ingredientIdState)
  const stepIds = reconcileIds(steps, stepIdState)

  const push = (
    nextName: string,
    nextDescription: string,
    nextYield: string,
    nextIngredients: StructuredIngredient[],
    nextSteps: StepRow[],
  ) => {
    onChange(
      emitRecipe(recipe, nextName, nextDescription, nextYield, nextIngredients, nextSteps),
    )
  }
  const pushIngredients = (next: Grouped<StructuredIngredient>) => {
    setIngredientIds(next.ids)
    push(name, description, recipeYield, next.rows, steps)
  }
  const pushSteps = (next: Grouped<StepRow>) => {
    setStepIds(next.ids)
    push(name, description, recipeYield, ingredients, next.rows)
  }
  const ingredientState = { rows: ingredients, ids: ingredientIds }
  const stepState = { rows: steps, ids: stepIds }

  return (
    <div className="space-y-4">
        <div className="space-y-2">
          <Label htmlFor="recipe-name">Name</Label>
          <Input
            id="recipe-name"
            dir="auto"
            value={name}
            onChange={(e) =>
              push(e.target.value, description, recipeYield, ingredients, steps)
            }
          />
        </div>

        <div className="space-y-2">
          <Label htmlFor="recipe-description">Description</Label>
          <Textarea
            id="recipe-description"
            dir="auto"
            value={description}
            rows={2}
            onChange={(e) =>
              push(name, e.target.value, recipeYield, ingredients, steps)
            }
          />
        </div>

        <div className="space-y-2">
          <Label htmlFor="recipe-yield">Yield</Label>
          <Input
            id="recipe-yield"
            dir="auto"
            value={recipeYield}
            onChange={(e) =>
              push(name, description, e.target.value, ingredients, steps)
            }
          />
        </div>

        <Separator />

        <div className="space-y-2">
          <div className="flex items-center justify-between gap-2">
            <h3 className="text-sm font-semibold">Ingredients</h3>
            <div className="flex gap-1.5">
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => pushIngredients(addGroup(ingredientState, emptyIngredient()))}
              >
                <PlusIcon />
                Add section
              </Button>
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => pushIngredients(addRow(ingredientState, emptyIngredient()))}
              >
                <PlusIcon />
                Add
              </Button>
            </div>
          </div>
          <div className="space-y-2">
            {groupRows(ingredients, ingredientIds).map((group) => (
              <div key={group.id} className="space-y-2">
                {showsHeading(group) && (
                  <Input
                    className="h-8 text-xs font-semibold tracking-wide uppercase"
                    placeholder="Section"
                    aria-label="Section name"
                    dir="auto"
                    value={group.section}
                    onChange={(e) => pushIngredients({
                      rows: renameGroup(ingredients, ingredientIds, group.id, e.target.value),
                      ids: ingredientIds,
                    })}
                  />
                )}
                {group.rows.map((ing, offset) => {
                  const i = group.start + offset
                  return (
                    <div key={i} className="grid grid-cols-12 gap-1.5">
                      <Input
                        className="col-span-3"
                        placeholder="Qty"
                        value={ing.quantity}
                        onChange={(e) => {
                          const next = ingredients.map((row, idx) =>
                            idx === i ? { ...row, quantity: e.target.value } : row,
                          )
                          push(name, description, recipeYield, next, steps)
                        }}
                      />
                      <Input
                        className="col-span-2"
                        placeholder="Unit"
                        dir="auto"
                        value={ing.unit}
                        onChange={(e) => {
                          const next = ingredients.map((row, idx) =>
                            idx === i ? { ...row, unit: e.target.value } : row,
                          )
                          push(name, description, recipeYield, next, steps)
                        }}
                      />
                      <Input
                        className="col-span-4"
                        placeholder="Food"
                        dir="auto"
                        value={ing.food}
                        onChange={(e) => {
                          const next = ingredients.map((row, idx) =>
                            idx === i ? { ...row, food: e.target.value } : row,
                          )
                          push(name, description, recipeYield, next, steps)
                        }}
                      />
                      <Input
                        className="col-span-2"
                        placeholder="Notes"
                        dir="auto"
                        value={ing.notes}
                        onChange={(e) => {
                          const next = ingredients.map((row, idx) =>
                            idx === i ? { ...row, notes: e.target.value } : row,
                          )
                          push(name, description, recipeYield, next, steps)
                        }}
                      />
                      <Button
                        type="button"
                        variant="ghost"
                        size="icon-sm"
                        className="col-span-1"
                        onClick={() => pushIngredients(removeRow(ingredientState, i, emptyIngredient()))}
                        title={t('common.removeIngredient')}
                      >
                        <Trash2Icon />
                        <span className="sr-only">{t('common.removeIngredient')}</span>
                      </Button>
                    </div>
                  )
                })}
              </div>
            ))}
          </div>
        </div>

        <Separator />

        <div className="space-y-2">
          <div className="flex items-center justify-between gap-2">
            <h3 className="text-sm font-semibold">Steps</h3>
            <div className="flex gap-1.5">
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => pushSteps(addGroup(stepState, emptyStep()))}
              >
                <PlusIcon />
                Add section
              </Button>
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => pushSteps(addRow(stepState, emptyStep()))}
              >
                <PlusIcon />
                Add
              </Button>
            </div>
          </div>
          <div className="space-y-2">
            {groupRows(steps, stepIds).map((group) => (
              <div key={group.id} className="space-y-2">
                {showsHeading(group) && (
                  <Input
                    className="h-8 text-xs font-semibold tracking-wide uppercase"
                    placeholder="Section"
                    aria-label="Step section name"
                    dir="auto"
                    value={group.section}
                    onChange={(e) => pushSteps({
                      rows: renameGroup(steps, stepIds, group.id, e.target.value),
                      ids: stepIds,
                    })}
                  />
                )}
                <ol className="space-y-2">
                  {group.rows.map((step, offset) => {
                    const i = group.start + offset
                    return (
                      <li key={i} className="flex gap-1.5">
                        <span className="mt-2 flex size-5 shrink-0 items-center justify-center rounded-full bg-primary/10 text-xs font-medium text-primary">
                          {i + 1}
                        </span>
                        <Textarea
                          className="min-h-16 flex-1"
                          dir="auto"
                          value={step.text}
                          rows={2}
                          onChange={(e) => {
                            const next = steps.map((row, idx) =>
                              idx === i ? { ...row, text: e.target.value } : row,
                            )
                            push(name, description, recipeYield, ingredients, next)
                          }}
                        />
                        <Button
                          type="button"
                          variant="ghost"
                          size="icon-sm"
                          className="mt-1"
                          onClick={() => pushSteps(removeRow(stepState, i, emptyStep()))}
                          title={t('common.removeStep')}
                        >
                          <Trash2Icon />
                          <span className="sr-only">{t('common.removeStep')}</span>
                        </Button>
                      </li>
                    )
                  })}
                </ol>
              </div>
            ))}
          </div>
        </div>

        {chips.length > 0 && (
          <>
            <Separator />
            <div>
              <h3 className="mb-2 text-sm font-semibold">Nutrition</h3>
              <p className="mb-2 text-xs text-muted-foreground">
                Recalculated from ingredients after you confirm.
              </p>
              <div className="flex flex-wrap gap-2">
                {chips.map(({ label, value }) => (
                  <div
                    key={label}
                    className="rounded-lg bg-muted px-2 py-1 text-xs"
                  >
                    <span className="text-muted-foreground">{label}: </span>
                    <span className="font-medium">{value}</span>
                  </div>
                ))}
              </div>
            </div>
          </>
        )}
    </div>
  )
}
