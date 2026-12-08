import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import { RulerIcon } from 'lucide-react'

import { api } from '@/lib/api'
import type { UnitSystem } from '@/lib/kitchen'
import type { SessionUser } from '@/types'
import { useOfflineScope } from '@/hooks/use-offline-scope'
import { useSession } from '@/hooks/use-session'
import { clearUnitOverride, rememberUnitDefault } from '@/hooks/use-unit-preference'
import { UnitToggle } from '@/components/kitchen/recipe-parts'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'

/**
 * The account's default for how recipe amounts are shown. Personal, so every user sees it, and saved on change
 * rather than with the admin form. A device choice made on a recipe page still wins until this is saved.
 */
export function RecipeUnitsCard() {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const { scope } = useOfflineScope()
  const { data: session } = useSession()
  const [busy, setBusy] = useState(false)

  async function choose(next: UnitSystem) {
    if (busy) return
    // Already the account default: nothing to save, but a device choice made on a recipe page should go.
    if (next === session?.recipe_units) {
      clearUnitOverride(scope)
      return
    }
    setBusy(true)
    try {
      const saved = await api.setRecipeUnits(next)
      // A session refetch that began before the save finished must not bring the old default back.
      await queryClient.cancelQueries({ queryKey: ['session'] })
      queryClient.setQueryData<SessionUser>(['session'], (old) => old && { ...old, recipe_units: saved.recipe_units })
      rememberUnitDefault(scope, saved.recipe_units)
      clearUnitOverride(scope)
    } catch {
      toast.error(t('settings.units.saveFailed'))
    } finally {
      setBusy(false)
    }
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <RulerIcon className="size-4" />
          {t('settings.units.title')}
        </CardTitle>
        <CardDescription>{t('settings.units.description')}</CardDescription>
      </CardHeader>
      <CardContent>
        <fieldset disabled={busy} className="contents">
          <UnitToggle value={session?.recipe_units ?? 'original'} onChange={choose} />
        </fieldset>
      </CardContent>
    </Card>
  )
}
