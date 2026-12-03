import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { toast } from 'sonner'
import { registerSW } from 'virtual:pwa-register'
import './index.css'
import i18n from './i18n'
import App from './App.tsx'
import { isNativeApp } from './lib/native/app-mode.ts'
import { installNativeBridge } from './lib/native/bridge.ts'
import { listenForLanguage } from './lib/native/locale.ts'
import { claimReload as claimReloadIn } from './lib/reload-guard.ts'
import { createUpdateController } from './lib/pwa-update.ts'
import { timerBackend } from './lib/timer-backend.ts'

function claimReload(): boolean {
  let store: Storage | undefined
  try {
    store = window.sessionStorage
  } catch {
    store = undefined
  }
  return claimReloadIn(store, Date.now())
}

// A chunk from the previous deploy is gone. Reloading fetches the new index;
// when it may not, the error is left to surface as before.
window.addEventListener('vite:preloadError', (event) => {
  if (!claimReload()) return
  event.preventDefault()
  window.location.reload()
})

// The native app's WebViews must not run the PWA worker: the app owns
// offline behaviour and updates. A WebView that once loaded the site as a
// browser can still have one, so remove it and its caches, then reload once
// to get off it if it controls this page. The par-* caches hold the last
// browser user's images, which this app's sign-out would never clear.
async function removeServiceWorker(controlled: boolean): Promise<void> {
  try {
    const registrations = await navigator.serviceWorker.getRegistrations()
    await Promise.all(registrations.map((registration) => registration.unregister()))
  } catch (error) {
    console.error('Could not unregister the service worker', error)
    return
  }
  try {
    if (typeof caches !== 'undefined') {
      const names = await caches.keys()
      const ours = (name: string) => name.startsWith('workbox-precache-') || name.startsWith('par-')
      await Promise.all(names.filter(ours).map((name) => caches.delete(name)))
    }
  } catch (error) {
    console.error('Could not delete the service worker caches', error)
  }
  if (controlled && claimReload()) window.location.reload()
}

if (isNativeApp()) {
  if ('serviceWorker' in navigator) void removeServiceWorker(navigator.serviceWorker.controller !== null)
} else {
  // Installed PWAs stay open for days, so poll for a new deploy. A new worker
  // waits: a visible tab gets a prompt, a hidden one reloads onto it unless a
  // kitchen timer (kept in memory only) would be lost.
  const UPDATE_CHECK_MS = 30 * 60 * 1000
  const updates = createUpdateController({
    isVisible: () => document.visibilityState === 'visible',
    timersActive: () => timerBackend().getSnapshot().some((timer) => !timer.done),
    prompt: () =>
      toast(i18n.t('appUpdate.available'), {
        id: 'pwa-update',
        duration: Infinity,
        dismissible: false,
        closeButton: false,
        action: { label: i18n.t('appUpdate.reload'), onClick: () => updates.requestReload() },
      }),
    apply: () => void updateSW(true),
    reload: () => window.location.reload(),
  })
  document.addEventListener('visibilitychange', () => updates.check())
  let watchingTimers = false
  // A timer that ends or is removed may free a waiting hidden tab.
  const watchTimers = () => {
    if (!updates.pending || watchingTimers) return
    watchingTimers = true
    timerBackend().subscribe(() => updates.check())
  }
  const updateSW = registerSW({
    immediate: true,
    onNeedRefresh() {
      updates.needRefresh()
      watchTimers()
    },
    // Any tab's Reload activates the worker for every tab: each one decides whether to reload.
    onNeedReload() {
      updates.workerChanged()
      watchTimers()
    },
    onRegisteredSW(_url, registration) {
      if (!registration) return
      setInterval(() => registration.update(), UPDATE_CHECK_MS)
      document.addEventListener('visibilitychange', () => {
        if (document.visibilityState === 'visible') registration.update()
      })
    },
  })
}

installNativeBridge()
// Before the first render: the app may send its language as soon as the page has loaded.
listenForLanguage(i18n)

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <App />
  </StrictMode>,
)
