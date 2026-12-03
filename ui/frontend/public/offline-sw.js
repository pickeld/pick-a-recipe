/* Recipe images for offline use, imported into the Workbox-generated service
 * worker the same way as push-sw.js.
 *
 * Images sit behind sign-in, and Cache Storage cannot vary on the session
 * cookie, so each user gets a cache of their own, named after the scope the
 * page writes to IndexedDB (par:scope:<origin>) once the server has confirmed
 * who is signed in. A purge deletes that key and every par-* cache. The key is
 * read again before storing, so an image that arrives after a purge is not
 * kept. Nothing else is cached at runtime.
 */

/* global self */

const IMAGE_CACHE = 'par-img-v1'
const MAX_IMAGES = 300
const IMAGE_PATH = /^\/api\/kitchen\/images\/[^/]+$/

function currentScope() {
  return new Promise((resolve) => {
    const opened = indexedDB.open('pick-a-recipe', 1)
    opened.onupgradeneeded = () => opened.result.createObjectStore('kv')
    opened.onerror = () => resolve(null)
    opened.onsuccess = () => {
      const db = opened.result
      const read = db.transaction('kv').objectStore('kv').get(`par:scope:${self.location.origin}`)
      read.onsuccess = () => resolve(typeof read.result === 'string' ? read.result : null)
      read.onerror = () => resolve(null)
      read.transaction.oncomplete = () => db.close()
    }
  })
}

async function keep(name, request, response) {
  try {
    const cache = await caches.open(name)
    await cache.put(request, response)
    const keys = await cache.keys()
    await Promise.all(keys.slice(0, Math.max(0, keys.length - MAX_IMAGES)).map((key) => cache.delete(key)))
  } catch {
    // Most likely the quota: give the space back rather than fail every image.
    await caches.delete(name)
  }
}

async function store(scope, request, response) {
  const name = `${IMAGE_CACHE}:${scope}`
  if ((await currentScope()) !== scope) return
  await keep(name, request, response)
  // A purge that landed while storing would leave the cache recreated under the old name.
  if ((await currentScope()) !== scope) await caches.delete(name)
}

async function image(event) {
  const scope = await currentScope()
  if (!scope) return fetch(event.request)
  const hit = await caches.match(event.request, { cacheName: `${IMAGE_CACHE}:${scope}` })
  if (hit) return hit
  const response = await fetch(event.request)
  if (response.status === 200) event.waitUntil(store(scope, event.request, response.clone()))
  return response
}

self.addEventListener('fetch', (event) => {
  const { request } = event
  if (request.method !== 'GET') return
  const url = new URL(request.url)
  if (url.origin !== self.location.origin || !IMAGE_PATH.test(url.pathname)) return
  event.respondWith(image(event))
})
