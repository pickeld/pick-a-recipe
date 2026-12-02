export type NativePlatform = 'ios' | 'android'

export type NativeAppInfo = { platform: NativePlatform; build: string; bridge: number }

// index.html carries a byte-identical copy so the class is set before first paint.
export const APP_UA_PATTERN = /\bPickARecipeApp\/(\d+(?:\.\d+)*) \((ios|android); bridge (\d+)\)/

export function detect(ua: string): NativeAppInfo | null {
  const match = APP_UA_PATTERN.exec(ua)
  if (!match) return null
  return { platform: match[2] === 'ios' ? 'ios' : 'android', build: match[1], bridge: Number(match[3]) }
}

export function nativeAppInfo(): NativeAppInfo | null {
  return typeof navigator === 'undefined' ? null : detect(navigator.userAgent)
}

export function isNativeApp(): boolean {
  return nativeAppInfo() !== null
}

export function nativePlatform(): NativePlatform | null {
  return nativeAppInfo()?.platform ?? null
}
