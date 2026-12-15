/* Retired service worker.
 *
 * Pick-a-Recipe no longer ships a PWA, but browsers that installed an earlier
 * version keep a worker registered at /sw.js with the old app shell
 * precached, and would keep serving it. The browser checks this URL for a new
 * worker on navigation: this one takes over, deletes its own caches, unregisters
 * itself and reloads the open pages onto the live site. Nothing registers it
 * any more, and it never handles a fetch, so a browser that never had a worker
 * is untouched.
 */

/* global self, caches */

self.addEventListener('install', () => {
  self.skipWaiting();
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    (async () => {
      try {
        const names = await caches.keys();
        // Same prefixes as removeServiceWorker in main.tsx: only the PWA's caches.
        const ours = (name) => name.startsWith('workbox-precache-') || name.startsWith('par-');
        await Promise.all(names.filter(ours).map((name) => caches.delete(name)));
      } catch (error) {
        // Nothing left to clean up if Cache Storage is unavailable.
      }
      await self.registration.unregister();
      const windows = await self.clients.matchAll({ type: 'window' });
      windows.forEach((client) => client.navigate(client.url).catch(() => undefined));
    })(),
  );
});
