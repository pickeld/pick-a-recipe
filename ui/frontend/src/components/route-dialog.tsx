import { createContext, useContext, useMemo, type ReactNode } from 'react'
import { useLocation } from 'react-router-dom'

import { modalParent } from '@/lib/modal-route'
import { modalRouteCloser } from '@/lib/native/navigation'
import { PageHeader } from '@/components/kitchen/bits'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'

const OverBackground = createContext(false)
const Chrome = createContext<'dialog' | 'page'>('dialog')

/** Renders the modal routes inside as dialogs over the background screen. */
export function ModalRoutes({ children }: { children: ReactNode }) {
  return <OverBackground.Provider value>{children}</OverBackground.Provider>
}

/**
 * A modal route's body: a dialog over the screen it was opened from, or the whole screen when loaded directly and
 * in the app, whose sheet supplies the chrome. `children` gets the function that closes it.
 */
export function RouteDialog({ title, description, className, parent, children }: {
  title: string
  description?: string
  className?: string
  /** The screen it closes onto, when that is not its path without the last segment. */
  parent?: string
  children: (close: () => void) => ReactNode
}) {
  const overBackground = useContext(OverBackground)
  const { pathname } = useLocation()
  const to = parent ?? modalParent(pathname)
  const close = useMemo(() => modalRouteCloser(to, { overBackground }), [to, overBackground])

  if (!overBackground) {
    return (
      <Chrome.Provider value="page">
        <div className="mx-auto max-w-2xl">
          <PageHeader title={title} description={description} />
          <div className="grid gap-4">{children(close)}</div>
        </div>
      </Chrome.Provider>
    )
  }
  return (
    <Dialog open onOpenChange={(open) => { if (!open) close() }}>
      <DialogContent className={className}>
        <DialogHeader>
          <DialogTitle>{title}</DialogTitle>
          {description && <DialogDescription>{description}</DialogDescription>}
        </DialogHeader>
        {children(close)}
      </DialogContent>
    </Dialog>
  )
}

/** A form's action row: the dialog footer in a dialog, a plain row on a page. */
export function FormFooter({ children }: { children: ReactNode }) {
  if (useContext(Chrome) === 'dialog') return <DialogFooter>{children}</DialogFooter>
  return <div className="flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">{children}</div>
}
