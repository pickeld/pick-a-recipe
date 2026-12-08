import { cn } from '@/lib/utils'

/**
 * The app's logo: the same art as the PWA, Android and iOS icons (assets/brand). Decorative, since
 * the app name is always written next to it.
 */
export function BrandLogo({ className }: { className?: string }) {
  return <img src="/icons/icon-192x192.png" alt="" aria-hidden="true" draggable={false} className={cn('shrink-0 object-contain', className)} />
}
