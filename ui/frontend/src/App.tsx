import { lazy, Suspense, useEffect, useLayoutEffect, useRef } from 'react'
import { BrowserRouter, Navigate, Route, Routes, useLocation } from 'react-router-dom'
import { QueryClient, useQueryClient } from '@tanstack/react-query'
import { backgroundLocation } from '@/lib/modal-route'
import { installSocketLifecycle } from '@/lib/socket'
import i18n from '@/i18n'
import { startLocaleBridge } from '@/lib/native/locale'
import { PERSIST_MAX_AGE_MS, PERSISTED_PREFIXES } from '@/lib/offline-cache'
import { OfflineQueryProvider } from '@/components/offline-query-provider'
import { ThemeProvider } from '@/components/theme-provider'
import { AppShell } from '@/components/app-shell'
import { NativeNavigationHost, RenderedOutlet } from '@/components/native-navigation-host'
import { RouteAnnouncer } from '@/components/route-focus'
import { ModalRoutes } from '@/components/route-dialog'
import { Toaster } from '@/components/ui/sonner'
import { isNativeApp } from '@/lib/native/app-mode'
import { TimerAlerts } from '@/components/kitchen/timers'
import { LoginPage } from '@/pages/login-page'
import { SetupPage } from '@/pages/setup-page'
import { HomePage } from '@/pages/home-page'
import { JobPage } from '@/pages/job-page'
import { TasksPage } from '@/pages/tasks-page'
import { SettingsPage } from '@/pages/settings-page'

// The kitchen pages load on first visit, so the extraction screens stay light.
const LibraryPage = lazy(() => import('@/pages/library-page').then((m) => ({ default: m.LibraryPage })))
const RecipePage = lazy(() => import('@/pages/recipe-page').then((m) => ({ default: m.RecipePage })))
const RecipeEditPage = lazy(() => import('@/pages/recipe-edit-page').then((m) => ({ default: m.RecipeEditPage })))
const AddToPlanPage = lazy(() => import('@/pages/add-to-plan-page').then((m) => ({ default: m.AddToPlanPage })))
const CookModePage = lazy(() => import('@/pages/cook-mode-page').then((m) => ({ default: m.CookModePage })))
const PlannerPage = lazy(() => import('@/pages/planner-page').then((m) => ({ default: m.PlannerPage })))
const ShoppingPage = lazy(() => import('@/pages/shopping-page').then((m) => ({ default: m.ShoppingPage })))
const ImportPage = lazy(() => import('@/pages/import-page').then((m) => ({ default: m.ImportPage })))
const ImportOptionsPage = lazy(() => import('@/pages/import-options-page').then((m) => ({ default: m.ImportOptionsPage })))
const EventsPage = lazy(() => import('@/pages/events-page').then((m) => ({ default: m.EventsPage })))
const EventPage = lazy(() => import('@/pages/event-page').then((m) => ({ default: m.EventPage })))
const CookLogPage = lazy(() => import('@/pages/cook-log-page').then((m) => ({ default: m.CookLogPage })))
const SharedRecipePage = lazy(() => import('@/pages/shared-recipe-page').then((m) => ({ default: m.SharedRecipePage })))

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      retry: 1,
      refetchOnWindowFocus: true,
    },
  },
})
// Persisted queries outlive their screens, or the saved cache would lose them after five minutes.
for (const prefix of PERSISTED_PREFIXES) queryClient.setQueryDefaults(prefix, { gcTime: PERSIST_MAX_AGE_MS })

function SocketLifecycle() {
  const client = useQueryClient()
  // A refetch already in flight may predate the reconnect, so it starts over.
  useEffect(() => installSocketLifecycle((queryKey) => void client.invalidateQueries({ queryKey }, { cancelRefetch: true })), [client])
  return null
}

// After the first render, so the app hears the page's locale once it has a screen to show.
function LocaleBridge() {
  useEffect(() => startLocaleBridge(i18n), [])
  return null
}

function AppRoutes() {
  const location = useLocation()
  // A modal route opened from a screen keeps that screen rendered under its dialog (browser only).
  const background = backgroundLocation(location.state)
  return (
    <>
      <Suspense fallback={null}>
      <Routes location={background ?? location}>
        {/* RenderedOutlet tells the native app when a screen has painted; redirects stay outside it */}
        <Route element={<RenderedOutlet />}>
          {/* Login is a bare page — Flask handles the actual OIDC redirect */}
          <Route path="/login" element={<LoginPage />} />
          {/* Bare too: no shell, since there is no session to render one for */}
          <Route path="/setup" element={<SetupPage />} />
          {/* Public share links work without a session */}
          <Route path="/s/:token" element={<SharedRecipePage />} />
          {/* Full screen, so the kitchen display has nothing else on it */}
          <Route path="/library/:recipeId/cook" element={<CookModePage />} />
        </Route>
        <Route element={<AppShell />}>
          <Route element={<RenderedOutlet />}>
            <Route path="/" element={<HomePage />} />
            <Route path="/jobs/:jobId" element={<JobPage />} />
            <Route path="/tasks" element={<TasksPage />} />
            <Route path="/settings" element={<SettingsPage />} />
            <Route path="/library" element={<LibraryPage />} />
            <Route path="/library/:recipeId" element={<RecipePage />} />
            {/* Modal routes: a native sheet in the app, a page when loaded directly */}
            <Route path="/library/:recipeId/edit" element={<RecipeEditPage />} />
            <Route path="/library/:recipeId/plan" element={<AddToPlanPage />} />
            <Route path="/planner" element={<PlannerPage />} />
            <Route path="/events" element={<EventsPage />} />
            <Route path="/events/:eventId" element={<EventPage />} />
            <Route path="/shopping" element={<ShoppingPage />} />
            <Route path="/import" element={<ImportPage />} />
            {/* App only (a sheet): the browser reviews an import inline on /import */}
            <Route path="/import/:token/options" element={<ImportOptionsPage />} />
            <Route path="/cook-log" element={<CookLogPage />} />
          </Route>
        </Route>
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
      </Suspense>
      {background && (
        <ModalRoutes>
          {/* Its own boundary, so loading a dialog never blanks the screen under it */}
          <Suspense fallback={null}>
            <Routes>
              <Route path="/library/:recipeId/edit" element={<RecipeEditPage />} />
              <Route path="/library/:recipeId/plan" element={<AddToPlanPage />} />
            </Routes>
          </Suspense>
        </ModalRoutes>
      )}
    </>
  )
}

const inApp = isNativeApp()

/**
 * Above the home indicator and any bar drawn over the page. --inset-bottom is 0 outside the app, so the browser keeps sonner's defaults.
 *
 * Sonner (2.0.8) always renders its live-region <section>, named "Notifications" and focusable (tabindex -1, which
 * nothing uses: its Alt+T hotkey focuses the toast list). The app still shows sonner toasts (only socket toasts go
 * native), so the live region stays; it just gets no name and no tabindex there. An unnamed <section> is no region,
 * so TalkBack no longer stops on it while it is empty.
 */
function AppToaster() {
  const ref = useRef<HTMLDivElement>(null)
  // Once, on mount: sonner 2.0.8 keeps the same <section> for its lifetime. Re-check this on a sonner
  // upgrade; e2e/library-shopping/app-mode.spec.ts fails if the tab stop comes back.
  useLayoutEffect(() => {
    if (inApp) ref.current?.querySelector('section')?.removeAttribute('tabindex')
  }, [])
  const toaster = (
    <Toaster
      position="bottom-center"
      richColors
      closeButton
      offset={{ bottom: 'calc(24px + var(--inset-bottom))' }}
      mobileOffset={{ bottom: 'calc(16px + var(--inset-bottom))' }}
      {...(inApp ? { customAriaLabel: '' } : {})}
    />
  )
  return inApp ? <div ref={ref} className="contents">{toaster}</div> : toaster
}

export default function App() {
  return (
    <OfflineQueryProvider client={queryClient}>
      <SocketLifecycle />
      <LocaleBridge />
      <ThemeProvider>
        <BrowserRouter>
          <NativeNavigationHost />
          {/* In the app the toaster comes before the routes in the DOM: placed after them, its region came
              right after the Sous Chef button, and TalkBack read the button as "in Notifications". The browser
              keeps it last, so toasts stay after the page in the keyboard order. */}
          {inApp && <AppToaster />}
          <AppRoutes />
          {!inApp && <AppToaster />}
          <TimerAlerts />
          <RouteAnnouncer />
        </BrowserRouter>
      </ThemeProvider>
    </OfflineQueryProvider>
  )
}
