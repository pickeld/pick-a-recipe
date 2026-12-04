import { PlayCircle } from 'lucide-react'
import { useTranslation } from 'react-i18next'

import { ExternalLink } from '@/components/external-link'
import { cn } from '@/lib/utils'
import { isNativeApp } from '@/lib/native/app-mode'
import { supportsComponent } from '@/lib/native/bridge'
import { clockTime, stepVideoUrl } from '@/lib/step-video'

/**
 * "Watch this step": the YouTube source at the second the step starts, in a new tab. Nothing for
 * other sources or steps without a time. In the app it shows only when the app declares the
 * `browser` component; without it ExternalLink could only copy the link.
 */
export function StepVideoLink({ sourceUrl, startS, className }: { sourceUrl: string | null | undefined; startS: number | null | undefined; className?: string }) {
  const { t } = useTranslation()
  const href = stepVideoUrl(sourceUrl, startS)
  if (!href || typeof startS !== 'number' || (isNativeApp() && !supportsComponent('browser'))) return null
  return (
    <ExternalLink
      href={href}
      data-testid="step-video"
      className={cn('no-print inline-flex items-center gap-1 text-sm text-primary hover:underline', className)}
    >
      <PlayCircle className="size-4" aria-hidden="true" />
      {t('recipe.watchStep', { time: clockTime(startS) })}
    </ExternalLink>
  )
}
