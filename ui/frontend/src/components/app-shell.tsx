import { Suspense, useCallback } from 'react'
import { Outlet } from 'react-router-dom'
import { toast } from 'sonner'
import { useTranslation } from 'react-i18next'

import { SidebarInset, SidebarProvider, SidebarTrigger } from '@/components/ui/sidebar'
import { AppSidebar } from '@/components/app-sidebar'
import { useOfflineSession } from '@/hooks/use-offline-scope'
import { useRememberUnitDefault } from '@/hooks/use-unit-preference'
import { RecipePreviewHost } from '@/components/recipe-preview-host'
import { TimerTray } from '@/components/kitchen/timers'
import { SousChefBubble } from '@/components/souschef/souschef-bubble'
import { useKitchenLive } from '@/components/kitchen/use-kitchen-live'
import { Separator } from '@/components/ui/separator'
import { usePageTitle } from '@/hooks/use-page-title'
import { isNativeApp } from '@/lib/native/app-mode'
import { post, reportListenerError as reportFailure } from '@/lib/native/bridge'
import { hasNativeToast } from '@/lib/platform'
import { useSocketEvent } from '@/lib/socket'
import type { JobFailedPayload } from '@/types'

function JobFailureNotice() {
  const { t } = useTranslation()
  useSocketEvent(
    'job_failed',
    useCallback((payload: JobFailedPayload) => {
      const message = payload.error?.trim() || t('job.failed')
      const key = `job-failed-${payload.job_id}`
      if (hasNativeToast()) {
        if (!post('toast', 'show', { kind: 'error', message, key })) reportFailure(new Error(`toast.show not delivered: ${key}`))
        return
      }
      // Stay up until dismissed. A short toast was gone before it could be read.
      toast.error(message, { duration: Infinity, id: key })
    }, [t]),
  )
  return null
}

function KitchenLive() {
  useKitchenLive()
  return null
}

export function AppShell() {
  useOfflineSession()
  useRememberUnitDefault()
  const title = usePageTitle()
  const hosts = (
    <>
      <JobFailureNotice />
      <KitchenLive />
      <RecipePreviewHost />
      <TimerTray />
    </>
  )
  // Fixed in a corner, so its place in the DOM only sets the reading order: after the screen, not before its h1.
  const bubble = <SousChefBubble />
  const outlet = (
    <Suspense fallback={null}>
      <Outlet />
    </Suspense>
  )

  // The native app supplies the navigation and title bar. The document itself
  // scrolls, so the WebView's pull-to-refresh can tell when it is at the top.
  if (isNativeApp()) {
    return (
      <>
        {hosts}
        <main className="min-w-0 p-4 md:p-6">{outlet}</main>
        {bubble}
      </>
    )
  }

  return (
    <SidebarProvider>
      {hosts}
      <AppSidebar />
      <SidebarInset>
        <header className="no-print flex h-14 shrink-0 items-center gap-2 border-b px-4">
          <SidebarTrigger className="-ms-1 rtl:-scale-x-100" />
          <Separator orientation="vertical" className="me-2 !h-4" />
          <h1 className="text-sm font-semibold">{title}</h1>
        </header>
        <div className="min-w-0 flex-1 overflow-auto p-4 md:p-6">{outlet}</div>
      </SidebarInset>
      {bubble}
    </SidebarProvider>
  )
}
