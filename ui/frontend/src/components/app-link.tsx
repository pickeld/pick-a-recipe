import type { ComponentProps } from 'react'
import { Link } from 'react-router-dom'

import { anchorPath, isPlainClick, proposeVisit } from '@/lib/native/navigation'

type AppLinkProps = ComponentProps<typeof Link> & {
  /** Runs only when the native shell took the visit, never for a browser navigation. */
  onVisitProposed?: () => void
}

/** A router link that, in the native app, proposes the visit to the shell instead of navigating in place. */
export function AppLink({ onClick, onVisitProposed, ...props }: AppLinkProps) {
  const { replace, reloadDocument, target, download } = props
  return (
    <Link
      data-app-link=""
      {...props}
      onClick={(event) => {
        onClick?.(event)
        if (!isPlainClick(event) || reloadDocument || download !== undefined || (target && target !== '_self')) return
        // The rendered href, so absolute and relative `to` values resolve as the browser would.
        const path = anchorPath(event.currentTarget.href)
        if (path === null || !proposeVisit(path, replace ? 'replace' : 'advance')) return
        event.preventDefault()
        onVisitProposed?.()
      }}
    />
  )
}
