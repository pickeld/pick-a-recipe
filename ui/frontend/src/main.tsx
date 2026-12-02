import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { registerSW } from 'virtual:pwa-register'
import './index.css'
import i18n from './i18n'
import App from './App.tsx'
import { isNativeApp } from './lib/native/app-mode.ts'
import { installNativeBridge } from './lib/native/bridge.ts'
import { installSpikeLifecycle } from './lib/native/spike-lifecycle.ts'
import { installTurboShim } from './lib/native/turbo-shim.ts'
import { claimReload as claimReloadIn } from './lib/reload-guard.ts'

const SPIKE = import.meta.env.VITE_PAR_SPIKE === '1'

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
// browser can still have one, so remove it and its precache, then reload once
// to get off it if it controls this page.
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
      await Promise.all(names.filter((name) => name.startsWith('workbox-precache-')).map((name) => caches.delete(name)))
    }
  } catch (error) {
    console.error('Could not delete the precache', error)
  }
  if (controlled && claimReload()) window.location.reload()
}

// P1-0 spike: controlled runs measure without a worker cache, in a browser too.
if (isNativeApp() || SPIKE) {
  if ('serviceWorker' in navigator) void removeServiceWorker(navigator.serviceWorker.controller !== null)
} else {
  // Installed PWAs stay open for days, so poll for a new deploy; autoUpdate
  // reloads the page once the new worker takes over.
  const UPDATE_CHECK_MS = 30 * 60 * 1000
  registerSW({
    immediate: true,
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

if (SPIKE) {
  // The harness picks the language with ?par_locale=en|he on the first load; the choice then persists.
  const url = new URL(window.location.href)
  const locale = url.searchParams.get('par_locale')
  if (locale === 'en' || locale === 'he') void i18n.changeLanguage(locale)
  if (url.searchParams.has('par_locale')) {
    url.searchParams.delete('par_locale')
    window.history.replaceState(window.history.state, '', url.pathname + url.search + url.hash)
  }
  installTurboShim(window, installSpikeLifecycle(window))
}

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <App />
  </StrictMode>,
)
