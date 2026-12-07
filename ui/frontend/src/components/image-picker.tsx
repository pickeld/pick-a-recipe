import { useRef, useState } from 'react'
import { ImagePlusIcon, Loader2Icon, StarIcon } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { toast } from 'sonner'
import { ownPhotoErrorKey } from '@/lib/own-photo'
import { cn } from '@/lib/utils'
import type { CandidateImage } from '@/types'

interface ImagePickerProps {
  images: CandidateImage[]
  value: number
  onChange: (index: number) => void
  /** Adds the user's own photo as a choice; the tile is shown only with it. */
  onUpload?: (file: File) => Promise<void>
  /** Told when an upload starts and ends, so the parent can hold Confirm until the photo is in. */
  onUploadingChange?: (busy: boolean) => void
}

export function ImagePicker({ images, value, onChange, onUpload, onUploadingChange }: ImagePickerProps) {
  const { t } = useTranslation()
  const fileRef = useRef<HTMLInputElement>(null)
  const [uploading, setUploading] = useState(false)
  if (images.length === 0 && !onUpload) return null

  return (
    <div className="space-y-2">
      {/* The AI-pick legend is its own line: inline brackets around the star reversed in RTL. */}
      <div className="space-y-0.5 text-xs text-muted-foreground">
        <p>{t('tasks.pickPhoto')}</p>
        {images.some((i) => i.is_best) && (
          <p className="flex items-center gap-1">
            <StarIcon className="size-3 shrink-0 text-amber-500" aria-hidden="true" />
            <span>{t('tasks.aiPick')}</span>
          </p>
        )}
      </div>
      <div className="grid grid-cols-3 gap-2 sm:grid-cols-4">
        {images.map((img) => (
          <button
            key={img.index}
            type="button"
            onClick={() => onChange(img.index)}
            aria-label={img.is_best ? t('tasks.photoAiPick', { n: img.index + 1 }) : t('tasks.photoAlt', { n: img.index + 1 })}
            aria-pressed={img.index === value}
            className={cn(
              'relative aspect-square overflow-hidden rounded-lg ring-2 transition-all focus-visible:outline-none focus-visible:ring-ring',
              img.index === value
                ? 'ring-primary'
                : 'ring-transparent hover:ring-muted-foreground/40',
            )}
          >
            <img
              src={`data:image/jpeg;base64,${img.data}`}
              alt=""
              className="size-full object-cover"
            />
            {img.is_best && (
              <span className="absolute top-1 end-1 rounded-full bg-amber-500 p-0.5">
                <StarIcon className="size-3 text-white" />
              </span>
            )}
          </button>
        ))}
        {onUpload && (
          <button
            type="button"
            disabled={uploading}
            onClick={() => fileRef.current?.click()}
            aria-label={t('tasks.ownPhoto')}
            className="flex aspect-square flex-col items-center justify-center gap-1 rounded-md border-2 border-dashed border-muted-foreground/40 text-xs text-muted-foreground hover:border-muted-foreground/70 disabled:opacity-60"
          >
            {uploading
              ? <Loader2Icon className="size-5 animate-spin" aria-hidden="true" />
              : <ImagePlusIcon className="size-5" aria-hidden="true" />}
            <span>{t('tasks.ownPhoto')}</span>
          </button>
        )}
      </div>
      {onUpload && (
        <input
          ref={fileRef}
          type="file"
          accept="image/*"
          className="hidden"
          onChange={async (e) => {
            const file = e.target.files?.[0]
            e.target.value = ''
            if (!file) return
            setUploading(true)
            onUploadingChange?.(true)
            try {
              await onUpload(file)
            } catch (err) {
              toast.error(t(ownPhotoErrorKey(err)))
            } finally {
              setUploading(false)
              onUploadingChange?.(false)
            }
          }}
        />
      )}
    </div>
  )
}
