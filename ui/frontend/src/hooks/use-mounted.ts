import { useEffect, useRef } from 'react'

/** False once the component has unmounted, so a late async answer (a native reply) can be dropped. */
export function useMounted() {
  const mounted = useRef(true)
  useEffect(() => {
    // Set again on mount: StrictMode unmounts and remounts once.
    mounted.current = true
    return () => {
      mounted.current = false
    }
  }, [])
  return mounted
}
