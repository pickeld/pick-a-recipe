import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { useParams } from 'react-router-dom'
import { Loader2 } from 'lucide-react'

import { kitchen } from '@/lib/kitchen'
import { appNavigate } from '@/lib/native/navigation'
import { Button } from '@/components/ui/button'
import { FormFooter, RouteDialog } from '@/components/route-dialog'
import { ReviewPanel } from '@/pages/import-page'

/**
 * /import/:token/options, a modal route the app opens once an import is staged (bridge level 2). It has its own
 * WebView, so it loads the batch by token; the browser keeps the review inline on /import and never comes here.
 */
export function ImportOptionsPage() {
  const { token = '' } = useParams()
  const { t } = useTranslation()
  // The token is spent by the commit, so a refetch could only turn a finished review into an error.
  const { data: staged, isError } = useQuery({
    queryKey: ['kitchen', 'import', 'staged', token],
    queryFn: () => kitchen.stagedImport(token),
    retry: false,
    staleTime: Infinity,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
  })

  return (
    <RouteDialog title={t('import.optionsTitle')} parent="/import">
      {(close) =>
        isError ? (
          <>
            <p className="text-sm text-muted-foreground">{t('import.optionsGone')}</p>
            <FormFooter><Button onClick={close}>{t('common.close')}</Button></FormFooter>
          </>
        ) : !staged ? <Loader2 className="size-5 animate-spin text-muted-foreground" />
        // Opening the recipe pushes it, and the shell dismisses this sheet on a push.
        : <ReviewPanel staged={staged} onDone={close} onOpenRecipe={(id) => appNavigate(`/library/${id}`)} />}
    </RouteDialog>
  )
}
