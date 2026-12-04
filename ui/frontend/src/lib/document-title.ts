export const APP_NAME = 'Pick-a-Recipe'

/**
 * The document title for a screen: "<screen> · Pick-a-Recipe" in a browser tab, the screen
 * alone in the native app, where Chromium names the WebView's root node after it (TalkBack's
 * stop on the WebView). An empty screen title gives the app's name.
 */
export function documentTitle(screen: string, app: boolean): string {
  const name = screen.trim()
  if (!name || name === APP_NAME) return APP_NAME
  return app ? name : `${name} · ${APP_NAME}`
}

type TitleTarget = { title: string }

let claims = 0

/**
 * A page that knows a better title than its route (a job page names its recipe) claims the
 * document title; the route's title leaves it alone until the returned release runs.
 */
export function claimDocumentTitle(title: string, target: TitleTarget = document): () => void {
  claims += 1
  target.title = title
  return () => {
    claims -= 1
  }
}

/**
 * Sets the route's title, unless a page claimed the title. Releasing a claim does not restore the
 * route's title: that relies on every release coming with a route change (React runs the page's
 * unmount cleanup before the next usePageTitle effect). Claim only from a route's own page.
 */
export function setRouteTitle(title: string, target: TitleTarget = document): void {
  if (claims === 0) target.title = title
}
