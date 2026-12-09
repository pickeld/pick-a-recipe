import { Fragment } from 'react'
import { useTranslation } from 'react-i18next'
import type { TFunction } from 'i18next'
import { groupIngredients } from '@/lib/ingredient-sections'
import { textDirection } from '@/lib/kitchen-format'
import { stepsFrom } from '@/lib/step-sections'
import { Badge } from '@/components/ui/badge'
import { ScrollArea } from '@/components/ui/scroll-area'
import { Separator } from '@/components/ui/separator'
import type {
  RecipeData,
  Instruction,
} from '@/types'

/** An ISO 8601 duration (PT1H30M) in the app language; '' when empty, as given when not parsable. */
function parseDuration(iso: string | null | undefined, t: TFunction): string {
  if (!iso) return ''
  const m = iso.match(/PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?/)
  if (!m) return iso
  const h = parseInt(m[1] ?? '0')
  const min = parseInt(m[2] ?? '0')
  if (h && min) return t('time.hm', { h, m: min })
  if (h) return t('time.h', { count: h })
  if (min) return t('time.m', { count: min })
  return iso
}

const NUTRITION_KEYS = ['calories', 'proteinContent', 'fatContent', 'carbohydrateContent', 'fiberContent', 'sugarContent', 'sodiumContent'] as const

function toStringArray(val: string[] | string | null | undefined): string[] {
  if (!val) return []
  if (Array.isArray(val)) return val
  return [val]
}

interface StepListProps {
  instructions: Instruction[]
  dir?: 'rtl' | 'ltr'
}

function StepNumber({ n }: { n: number }) {
  return (
    <span className="mt-0.5 flex size-5 shrink-0 items-center justify-center rounded-full bg-primary/10 text-xs font-medium text-primary">
      {n}
    </span>
  )
}

function StepList({ instructions, dir }: StepListProps) {
  const rows = stepsFrom(instructions).filter((row) => row.text.trim())
  return (
    <ol className="selectable space-y-2" dir={dir}>
      {groupIngredients(rows).map((group) =>
        group.section ? (
          <li key={group.start}>
            <p className="mb-1 text-xs font-semibold uppercase tracking-wide text-muted-foreground">
              {group.section}
            </p>
            <ol className="space-y-1.5 ps-2">
              {group.rows.map((step, offset) => (
                <li key={offset} className="flex gap-2">
                  <StepNumber n={group.start + offset + 1} />
                  <span>{step.text}</span>
                </li>
              ))}
            </ol>
          </li>
        ) : (
          group.rows.map((step, offset) => (
            <li key={group.start + offset} className="flex gap-2">
              <StepNumber n={group.start + offset + 1} />
              <span>{step.text}</span>
            </li>
          ))
        ),
      )}
    </ol>
  )
}

interface RecipeViewProps {
  recipe: RecipeData
}

export function RecipeView({ recipe }: RecipeViewProps) {
  const { t } = useTranslation()
  const prepTime = parseDuration(recipe.prepTime, t)
  const cookTime = parseDuration(recipe.cookTime, t)
  const totalTime = parseDuration(recipe.totalTime, t)

  const structuredIngredients = recipe.recipeIngredients ?? []
  const flatIngredients = recipe.recipeIngredient ?? []
  const hasStructured = structuredIngredients.length > 0
  const contentDir = textDirection(
    typeof recipe.inLanguage === 'string' ? recipe.inLanguage : '',
    recipe.name,
    ...flatIngredients.slice(0, 5),
    ...structuredIngredients.slice(0, 5).map((i) => i.food),
    ...stepsFrom(recipe.recipeInstructions).slice(0, 3).map((s) => s.text),
  )

  const categories = toStringArray(recipe.recipeCategory)
  const cuisines = toStringArray(recipe.recipeCuisine)
  const keywords = toStringArray(recipe.keywords)
    .flatMap((k) => k.split(',').map((s) => s.trim()))
    .filter(Boolean)

  const nutrition = recipe.nutrition
  const nutritionChips = NUTRITION_KEYS.flatMap((key) =>
    nutrition?.[key] ? [{ key, value: nutrition[key] }] : [],
  )

  return (
    <ScrollArea className="max-h-[60vh]">
      <div className="space-y-4 pe-2">
        <div dir={contentDir}>
          <h2 className="text-lg font-semibold">{recipe.name}</h2>
          {recipe.description && (
            <p className="mt-1 text-sm text-muted-foreground">{recipe.description}</p>
          )}
        </div>

        {(recipe.recipeYield || prepTime || cookTime || totalTime) && (
          <div className="flex flex-wrap gap-3 text-xs text-muted-foreground">
            {recipe.recipeYield && (
              <span>
                <span className="font-medium text-foreground">{t('editor.yield')}</span>{' '}
                {recipe.recipeYield}
              </span>
            )}
            {prepTime && (
              <span>
                <span className="font-medium text-foreground">{t('editor.prep')}</span>{' '}
                {prepTime}
              </span>
            )}
            {cookTime && (
              <span>
                <span className="font-medium text-foreground">{t('editor.cook')}</span>{' '}
                {cookTime}
              </span>
            )}
            {totalTime && (
              <span>
                <span className="font-medium text-foreground">{t('editor.total')}</span>{' '}
                {totalTime}
              </span>
            )}
          </div>
        )}

        {(categories.length > 0 || cuisines.length > 0 || keywords.length > 0) && (
          <div className="flex flex-wrap gap-1">
            {categories.map((c) => (
              <Badge key={c} variant="secondary">{c}</Badge>
            ))}
            {cuisines.map((c) => (
              <Badge key={c} variant="outline">{c}</Badge>
            ))}
            {keywords.map((k) => (
              <Badge key={k} variant="ghost">{k}</Badge>
            ))}
          </div>
        )}

        <Separator />

        {(hasStructured || flatIngredients.length > 0) && (
          <div className="selectable">
            <h3 className="mb-2 text-sm font-semibold">{t('recipe.ingredients')}</h3>
            {hasStructured ? (
              <div className="grid grid-cols-1 gap-1 sm:grid-cols-2" dir={contentDir}>
                {groupIngredients(structuredIngredients).map((group) => (
                  <Fragment key={group.start}>
                    {group.section && (
                      <p className="col-span-full mt-3 mb-1 text-xs font-semibold tracking-wide text-muted-foreground uppercase">
                        {group.section}
                      </p>
                    )}
                    {group.rows.map((ing, offset) => (
                      <div key={group.start + offset} className="flex gap-1 text-sm">
                        <span className="font-medium text-foreground">
                          {[ing.quantity, ing.unit].filter(Boolean).join('\u00a0')}
                        </span>
                        <span className="text-muted-foreground">
                          {ing.food}
                          {ing.notes ? ` (${ing.notes})` : ''}
                        </span>
                      </div>
                    ))}
                  </Fragment>
                ))}
              </div>
            ) : (
              <div className="grid grid-cols-1 gap-1 sm:grid-cols-2" dir={contentDir}>
                {flatIngredients.map((ing, i) => (
                  <p key={i} className="text-sm">{ing}</p>
                ))}
              </div>
            )}
          </div>
        )}

        {recipe.recipeInstructions && recipe.recipeInstructions.length > 0 && (
          <>
            <Separator />
            <div>
              <h3 className="mb-2 text-sm font-semibold">{t('recipe.steps')}</h3>
              <StepList instructions={recipe.recipeInstructions} dir={contentDir} />
            </div>
          </>
        )}

        {nutritionChips.length > 0 && (
          <>
            <Separator />
            <div>
              <h3 className="mb-2 text-sm font-semibold">{t('nutrition.title')}</h3>
              {recipe.nutritionIncomplete && <Badge variant="outline" className="mb-2 border-amber-500">{t('nutrition.incomplete')}</Badge>}
              <div className="flex flex-wrap gap-2">
                {nutritionChips.map(({ key, value }) => (
                  <div
                    key={key}
                    className="rounded-lg bg-muted px-2 py-1 text-xs"
                  >
                    <span className="text-muted-foreground">{t(`nutrition.keys.${key}`)}: </span>
                    <span className="font-medium">{value}</span>
                  </div>
                ))}
              </div>
            </div>
          </>
        )}
      </div>
    </ScrollArea>
  )
}
