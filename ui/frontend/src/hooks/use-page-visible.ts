import { useSyncExternalStore } from 'react'

import { isPageVisible, subscribePageVisibility } from '@/lib/platform'

export function usePageVisible(): boolean {
  return useSyncExternalStore(subscribePageVisibility, isPageVisible)
}
