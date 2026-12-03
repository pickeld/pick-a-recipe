import { useEffect } from 'react'
import { useLocation } from 'react-router-dom'
import { useTranslation } from 'react-i18next'

import { backgroundLocation } from '@/lib/modal-route'
import { titleKey } from '@/lib/route-titles'
import { isNativeApp } from '@/lib/native/app-mode'
import { post } from '@/lib/native/bridge'

/**
 * Translated title of the current screen, or of the screen under a modal
 * route's dialog. In the native app it is also sent as the `page` title, which
 * replaces the title the app took from parity.yaml. It is re-sent for every
 * navigation, not only when the text changes, because the app may be showing
 * a new native screen that has no title yet.
 */
export function usePageTitle(): string {
  const location = useLocation()
  const { t } = useTranslation()
  const title = t(titleKey((backgroundLocation(location.state) ?? location).pathname))

  useEffect(() => {
    if (isNativeApp()) post('page', 'title', { title })
  }, [title, location.key])

  return title
}
