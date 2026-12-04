import type { ReactNode } from 'react'

import { isNativeApp } from '@/lib/native/app-mode'

/**
 * A screen's own title. In the app the native title bar already shows it, so here it is the page's one h1 for
 * screen readers and route focus only (the app shell renders no h1). In the browser it is a visible h2 under the
 * shell header's h1.
 */
export function ScreenHeading({ className, children }: { className?: string; children: ReactNode }) {
  return isNativeApp() ? <h1 className="sr-only">{children}</h1> : <h2 className={className}>{children}</h2>
}
