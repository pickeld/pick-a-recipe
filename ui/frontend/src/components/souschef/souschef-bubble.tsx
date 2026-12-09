import { lazy, Suspense, useRef, useState } from 'react'
import { useLocation } from 'react-router-dom'
import { useTranslation } from 'react-i18next'
import { ChefHat, Loader2, X } from 'lucide-react'

import { cn } from '@/lib/utils'
import { recipeModeId } from '@/lib/recipe-chat'
import { useOverlay } from '@/components/ui/use-overlay'

const SousChefChat = lazy(() => import('@/components/souschef/souschef-chat').then((m) => ({ default: m.SousChefChat })))
const SousChefRecipeChat = lazy(() => import('@/components/souschef/souschef-recipe-chat').then((m) => ({ default: m.SousChefRecipeChat })))

const isPhone = () => window.matchMedia('(max-width: 639px)').matches

export function SousChefBubble() {
  const { t } = useTranslation()
  const location = useLocation()
  const [open, setOpen] = useState(false)
  // Full screen on a phone: native back closes the chat before it pops the screen.
  useOverlay(open, () => setOpen(false))
  // Stays mounted once opened, so closing the window keeps the conversation.
  const [loaded, setLoaded] = useState(false)
  const [path, setPath] = useState(location.pathname)
  // On a recipe page the chat is about that recipe until the user switches back to the library.
  const recipeId = recipeModeId(location.pathname)
  const [lastRecipe, setLastRecipe] = useState<string | null>(null)
  const [libraryFor, setLibraryFor] = useState<string | null>(null)
  if (recipeId && recipeId !== lastRecipe) setLastRecipe(recipeId)
  const recipeMode = !!recipeId && libraryFor !== recipeId
  const panelRef = useRef<HTMLDivElement>(null)

  // Full screen on a phone, so following a recipe link has to get out of the way.
  if (path !== location.pathname) {
    setPath(location.pathname)
    if (open && isPhone()) setOpen(false)
  }

  // In the app the shell takes the visit and the path stays put.
  const dismissOnPhone = () => {
    if (isPhone()) setOpen(false)
  }

  const toggle = () => {
    setLoaded(true)
    setOpen((v) => !v)
  }

  return (
    <div className="no-print">
      {loaded && (
        <div
          ref={panelRef}
          role="dialog"
          aria-label={t('nav.souschef')}
          onKeyDown={(e) => {
            // Select menus and the draft editor portal out of the panel and handle their own Escape.
            if (e.key === 'Escape' && panelRef.current?.contains(e.target as Node)) setOpen(false)
          }}
          className={cn(
            'fixed inset-0 z-50 flex flex-col overflow-hidden bg-background',
            'sm:inset-auto sm:end-6 sm:bottom-24 sm:h-[min(40rem,calc(100dvh-8rem))] sm:w-[26rem] sm:rounded-2xl sm:border sm:shadow-2xl',
            open ? 'animate-in fade-in-0 slide-in-from-bottom-4' : 'hidden',
          )}
        >
          <Suspense fallback={<div className="flex flex-1 items-center justify-center"><Loader2 className="size-5 animate-spin text-muted-foreground" /></div>}>
            {lastRecipe && (
              <div className={cn('flex min-h-0 flex-1 flex-col', !recipeMode && 'hidden')}>
                <SousChefRecipeChat
                  recipeId={lastRecipe}
                  open={open && recipeMode}
                  onClose={() => setOpen(false)}
                  onLibrary={() => setLibraryFor(recipeId)}
                />
              </div>
            )}
            <div className={cn('flex min-h-0 flex-1 flex-col', recipeMode && 'hidden')}>
              {recipeId && !recipeMode && (
                <button
                  type="button"
                  onClick={() => setLibraryFor(null)}
                  className="border-b bg-muted/40 px-3 py-1.5 text-start text-xs font-medium text-primary hover:bg-muted"
                >
                  {t('souschef.recipe.askAbout')}
                </button>
              )}
              <SousChefChat open={open && !recipeMode} onClose={() => setOpen(false)} onVisitProposed={dismissOnPhone} />
            </div>
          </Suspense>
        </div>
      )}
      <button
        type="button"
        onClick={toggle}
        aria-expanded={open}
        aria-label={open ? t('souschef.close') : t('souschef.open')}
        title={open ? t('souschef.close') : t('souschef.open')}
        className={cn(
          'fixed end-6 bottom-6 z-50 flex size-14 items-center justify-center rounded-full bg-primary text-primary-foreground shadow-lg transition-transform hover:scale-105 focus-visible:ring-4 focus-visible:ring-ring/50 focus-visible:outline-none',
          open && 'max-sm:hidden',
        )}
      >
        {open ? <X className="size-6" /> : <ChefHat className="size-6" />}
      </button>
    </div>
  )
}
