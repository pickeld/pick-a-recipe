import { useState } from 'react'
import { ChevronDownIcon } from 'lucide-react'

import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { selectTriggerClass } from '@/components/ui/select-trigger'
import { hasNativeChrome, nativeSelect, type NativeSelectOption } from '@/lib/native/chrome'
import { cn } from '@/lib/utils'

type NativeSelectProps = {
  value: string | undefined
  onValueChange: (value: string) => void
  options: readonly NativeSelectOption[]
  /** The picker's heading in the app; defaults to the aria-label. */
  title?: string
  placeholder?: string
  size?: 'sm' | 'default'
  className?: string
  id?: string
  'aria-label'?: string
  disabled?: boolean
}

/** The app's own picker at bridge 2; otherwise a Radix Select with the same options. */
export function NativeSelect({ value, onValueChange, options, title, placeholder, size = 'default', className, ...trigger }: NativeSelectProps) {
  const [webOpen, setWebOpen] = useState<boolean | null>(null)
  if (webOpen === null && hasNativeChrome('select')) {
    const current = options.find((option) => option.value === value)
    const open = async () => {
      const chosen = await nativeSelect(options, value, title ?? trigger['aria-label'])
      if (chosen === undefined) setWebOpen(true)
      else if (chosen !== null && chosen !== value) onValueChange(chosen)
    }
    return (
      <button
        type="button"
        data-slot="select-trigger"
        data-size={size}
        {...(current ? {} : { 'data-placeholder': '' })}
        className={cn(selectTriggerClass, className)}
        onClick={() => void open()}
        {...trigger}
      >
        <span data-slot="select-value">{current?.label ?? placeholder}</span>
        <ChevronDownIcon className="pointer-events-none size-4 text-muted-foreground" />
      </button>
    )
  }
  return (
    <Select value={value} onValueChange={onValueChange} {...(webOpen === null ? {} : { open: webOpen, onOpenChange: setWebOpen })}>
      <SelectTrigger size={size} className={className} {...trigger}>
        <SelectValue placeholder={placeholder} />
      </SelectTrigger>
      <SelectContent>
        {options.map((option) => (
          <SelectItem key={option.value} value={option.value} disabled={option.disabled}>{option.label}</SelectItem>
        ))}
      </SelectContent>
    </Select>
  )
}
