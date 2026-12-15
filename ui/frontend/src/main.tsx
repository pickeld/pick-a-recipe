import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import './index.css'
import i18n from './i18n'
import App from './App.tsx'
import { installNativeBridge } from './lib/native/bridge.ts'
import { listenForLanguage } from './lib/native/locale.ts'
import { claimReload as claimReloadIn } from './lib/reload-guard.ts'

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

// The site no longer ships a service worker. Browsers that loaded an earlier
// version still have one (and its precached shell), so remove it and its
// caches, then reload once to get off it if it controls this page. The par-*
// caches hold the last user's images, which sign-out would never clear.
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

if ('serviceWorker' in navigator) void removeServiceWorker(navigator.serviceWorker.controller !== null)

installNativeBridge()
// Before the first render: the app may send its language as soon as the page has loaded.
listenForLanguage(i18n)

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <App />
  </StrictMode>,
)
