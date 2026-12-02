import type { ComponentProps } from 'react'
import { useTranslation } from 'react-i18next'
import { toast } from 'sonner'

import { isNativeApp } from '@/lib/native/app-mode'
import { isPlainClick } from '@/lib/native/navigation'
import { platform } from '@/lib/platform'

/** An off-site link: a normal new-tab anchor in the browser; the app opens a plain click on an http(s) link in the system browser. */
export function ExternalLink({ onClick, target = '_blank', rel = 'noopener noreferrer', ...props }: ComponentProps<'a'>) {
  const { t } = useTranslation()
  return (
    <a
      target={target}
      rel={rel}
      {...props}
      onClick={(event) => {
        onClick?.(event)
        const { href, protocol } = event.currentTarget
        if (!isNativeApp() || !isPlainClick(event) || (protocol !== 'http:' && protocol !== 'https:')) return
        event.preventDefault()
        platform.openExternal(href).catch(() =>
          platform.clipboard.write(href).then(() => toast.success(t('platform.linkCopied')), () => toast.error(t('platform.openFailed'))),
        )
      }}
    />
  )
}
