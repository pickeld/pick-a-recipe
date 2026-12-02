import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { registerSW } from 'virtual:pwa-register'
import './index.css'
import './i18n'
import App from './App.tsx'
import { isNativeApp } from './lib/native/app-mode.ts'
import { installNativeBridge } from './lib/native/bridge.ts'

const RELOAD_KEY = 'par:reloaded-at'
const RELOAD_WINDOW_MS = 60 * 1000

/** Allows one automatic reload per tab per minute, so a reload that does not help cannot loop. */
function claimReload(): boolean {
  try {
    const age = Date.now() - Number(sessionStorage.getItem(RELOAD_KEY))
    if (age >= 0 && age < RELOAD_WINDOW_MS) return false
    sessionStorage.setItem(RELOAD_KEY, String(Date.now()))
    return true
  } catch {
    return false
  }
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

if (isNativeApp()) {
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

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <App />
  </StrictMode>,
)
