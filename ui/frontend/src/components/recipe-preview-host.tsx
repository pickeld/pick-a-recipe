import { useCallback, useEffect, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import { useTranslation } from 'react-i18next'

import { usePageVisible } from '@/hooks/use-page-visible'
import { api } from '@/lib/api'
import { isNativeApp } from '@/lib/native/app-mode'
import { isPageVisible } from '@/lib/platform'
import { pickUnseenPreview } from '@/lib/preview-queue'
import { targetName } from '@/lib/target-name'
import { useSocketEvent } from '@/lib/socket'
import type { PendingUpload, RecipeData } from '@/types'
import { RecipeEditForm } from '@/components/recipe-edit-form'
import { ImagePicker } from '@/components/image-picker'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'

interface PreviewState {
  uploadId: string
  pendingUpload: PendingUpload
  selectedImageIndex: number
  recipe: RecipeData
}

/**
 * The "show a preview first" dialog. It used to live only on the home page,
 * so a recipe that finished while you were on Tasks or a job never appeared.
 */
export function RecipePreviewHost() {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const [preview, setPreview] = useState<PreviewState | null>(null)
  const shown = useRef<Set<string>>(new Set())
  const visible = usePageVisible()

  const { data } = useQuery({
    queryKey: ['pending-uploads'],
    queryFn: () => api.getPendingUploads(),
    staleTime: 0,
    refetchInterval: 15000,
  })

  // A hidden page (another app tab, or a background browser tab) leaves the upload unseen for when it is back.
  const openPreview = useCallback((upload: PendingUpload) => {
    if (!upload.upload_id || !upload.recipe || shown.current.has(upload.upload_id)) return
    if (!isPageVisible()) return
    shown.current.add(upload.upload_id)
    setPreview({
      uploadId: upload.upload_id,
      pendingUpload: upload,
      selectedImageIndex: upload.best_image_index ?? 0,
      recipe: structuredClone(upload.recipe),
    })
    toast.info(t('tasks.previewWaiting', { name: upload.recipe.name || t('job.untitled') }))
  }, [t])

  useEffect(() => {
    if (preview || !visible) return
    const next = pickUnseenPreview(data?.pending_uploads ?? [], shown.current)
    if (next) openPreview(next)
  }, [data, preview, visible, openPreview])

  useSocketEvent(
    'recipe_preview',
    useCallback(
      (payload: {
        job_id: string
        upload_id: string | null
        recipe: RecipeData
        image_data: string | null
        candidate_images: PendingUpload['candidate_images']
        best_image_index: number
        output_target: string
      }) => {
        if (!payload.upload_id) return
        openPreview({
          upload_id: payload.upload_id,
          job_id: payload.job_id,
          recipe: payload.recipe,
          output_target: payload.output_target,
          best_image_index: payload.best_image_index,
          selected_image_index: payload.best_image_index,
          image_data: payload.image_data ?? undefined,
          candidate_images: payload.candidate_images ?? [],
        })
        void queryClient.invalidateQueries({ queryKey: ['pending-uploads'] })
        void queryClient.invalidateQueries({ queryKey: ['jobs'] })
      },
      [openPreview, queryClient],
    ),
  )

  // Confirm and Cancel wait for an own photo still uploading, or the old choice would be published.
  const [photoUploading, setPhotoUploading] = useState(false)

  const confirmUpload = useMutation({
    mutationFn: (state: PreviewState) =>
      api.confirmPendingUpload(state.uploadId, {
        selected_image_index: state.selectedImageIndex,
        recipe: state.recipe,
      }),
    onSuccess: () => {
      setPreview(null)
      void queryClient.invalidateQueries({ queryKey: ['pending-uploads'] })
      void queryClient.invalidateQueries({ queryKey: ['jobs'] })
      toast.success(t('tasks.uploadConfirmed'))
    },
    onError: (err: Error) => {
      toast.error(err.message)
    },
  })

  const cancelUpload = useMutation({
    mutationFn: (uploadId: string) => api.cancelPendingUpload(uploadId),
    onSuccess: () => {
      setPreview(null)
      void queryClient.invalidateQueries({ queryKey: ['pending-uploads'] })
      void queryClient.invalidateQueries({ queryKey: ['jobs'] })
      toast.info(t('tasks.uploadCancelled'))
    },
    onError: (err: Error) => {
      toast.error(err.message)
    },
  })

  return (
    <Dialog
      // In the app a hidden tab keeps the draft but must not hold an open overlay.
      open={preview !== null && (visible || !isNativeApp())}
      onOpenChange={(open) => {
        if (!open) setPreview(null)
      }}
    >
      <DialogContent className="flex max-h-[calc(100svh-1rem)] flex-col gap-4 overflow-y-auto overscroll-contain sm:max-w-2xl">
        <DialogHeader className="shrink-0 pe-8">
          <DialogTitle>{t('tasks.reviewTitle')}</DialogTitle>
          {preview && (
            <DialogDescription>
              {t('tasks.reviewBodyTo', { target: targetName(preview.pendingUpload.output_target, t) })}
            </DialogDescription>
          )}
        </DialogHeader>

        {preview && (
          <div className="space-y-4">
            <ImagePicker
              images={preview.pendingUpload.candidate_images ?? []}
              value={preview.selectedImageIndex}
              onChange={(index) =>
                setPreview((current) =>
                  current ? { ...current, selectedImageIndex: index } : current,
                )
              }
              onUpload={async (file) => {
                const photo = await api.addPendingUploadImage(preview.uploadId, file)
                setPreview((current) =>
                  current && current.uploadId === preview.uploadId
                    ? {
                        ...current,
                        pendingUpload: {
                          ...current.pendingUpload,
                          candidate_images: [...(current.pendingUpload.candidate_images ?? []), photo],
                        },
                        selectedImageIndex: photo.index,
                      }
                    : current,
                )
              }}
              onUploadingChange={setPhotoUploading}
            />
            <RecipeEditForm
              key={preview.uploadId}
              recipe={preview.recipe}
              onChange={(recipe) =>
                setPreview((current) => (current ? { ...current, recipe } : current))
              }
            />
          </div>
        )}

        <DialogFooter className="sticky bottom-0 z-10 mb-0 shrink-0 bg-muted">
          <Button
            variant="outline"
            onClick={() => {
              if (preview) cancelUpload.mutate(preview.uploadId)
            }}
            disabled={cancelUpload.isPending || photoUploading}
          >
            {t('common.cancel')}
          </Button>
          <Button
            onClick={() => {
              if (preview) confirmUpload.mutate(preview)
            }}
            disabled={confirmUpload.isPending || photoUploading}
          >
            {t('tasks.confirmUpload')}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
