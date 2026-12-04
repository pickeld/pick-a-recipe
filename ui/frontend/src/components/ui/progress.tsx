import * as React from "react"
import { Progress as ProgressPrimitive } from "radix-ui"

import { cn } from "@/lib/utils"

function Progress({
  className,
  value,
  getValueLabel,
  ...props
}: React.ComponentProps<typeof ProgressPrimitive.Root>) {
  return (
    <ProgressPrimitive.Root
      data-slot="progress"
      className={cn(
        "relative flex h-1 w-full items-center overflow-x-hidden rounded-full bg-muted",
        className
      )}
      value={value}
      // The name goes into aria-valuetext too: Android WebView 151+ puts an aria-label on a progressbar
      // where TalkBack 16 doesn't read it ("0%, Progress bar"), but speaks the value text.
      getValueLabel={getValueLabel ?? ((v, max) => {
        const pct = `${Math.round((v / max) * 100)}%`
        return props['aria-label'] ? `${props['aria-label']}: ${pct}` : pct
      })}
      {...props}
    >
      <ProgressPrimitive.Indicator
        data-slot="progress-indicator"
        className="size-full flex-1 bg-primary transition-all"
        style={{ transform: `translateX(-${100 - (value || 0)}%)` }}
      />
    </ProgressPrimitive.Root>
  )
}

export { Progress }
