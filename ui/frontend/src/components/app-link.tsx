import type { ComponentProps } from 'react'
import { Link, useHref } from 'react-router-dom'

import { isPlainClick, proposeVisit } from '@/lib/native/navigation'

/** A router link that, in the native app, proposes the visit to the shell instead of navigating in place. */
export function AppLink({ onClick, ...props }: ComponentProps<typeof Link>) {
  const { to, relative, replace, reloadDocument, target, download } = props
  const href = useHref(to, { relative })
  return (
    <Link
      data-app-link=""
      {...props}
      onClick={(event) => {
        onClick?.(event)
        if (!isPlainClick(event) || reloadDocument || download !== undefined || (target && target !== '_self')) return
        if (proposeVisit(href, replace ? 'replace' : 'advance')) event.preventDefault()
      }}
    />
  )
}
