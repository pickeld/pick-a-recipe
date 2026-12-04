import { useCallback, useEffect, useState } from 'react'
import { useParams } from 'react-router'
import { useTranslation } from 'react-i18next'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import { HomeIcon, ListChecksIcon } from 'lucide-react'
import { AppLink } from '@/components/app-link'
import { JobCard } from '@/components/job-card'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import { Card, CardHeader, CardTitle, CardDescription } from '@/components/ui/card'
import { useNativeConfirm } from '@/components/ui/native-confirm'
import { api } from '@/lib/api'
import { formatServerTime } from '@/lib/date-format'
import { documentTitle, claimDocumentTitle } from '@/lib/document-title'
import { jobTitle } from '@/lib/job-title'
import { isNativeApp } from '@/lib/native/app-mode'
import { appNavigate } from '@/lib/native/navigation'
import { hasNativeToast } from '@/lib/platform'
import { useJobRoom, useSocketEvent, useTransitionEvent } from '@/lib/socket'
import type { Job, JobProgressPayload, JobCompletePayload, JobFailedPayload, JobTransitionPayload } from '@/types'

export function JobPage() {
  const { jobId } = useParams<{ jobId: string }>()
  const { t, i18n } = useTranslation()
  const queryClient = useQueryClient()
  const [cancelling, setCancelling] = useState(false)
  const [retrying, setRetrying] = useState(false)
  const [confirm, confirmDialog] = useNativeConfirm()

  const queryKey = ['job', jobId]

  const { data: job, isLoading, isError, error } = useQuery<Job>({
    queryKey,
    queryFn: () => api.getJob(jobId!),
    enabled: !!jobId,
    retry: (count, err) => {
      if (err instanceof Error && 'status' in err && (err as { status: number }).status === 404) {
        return false
      }
      return count < 2
    },
  })

  // Named after its recipe, over the route's own "Job progress".
  const heading = (job && jobTitle(job, t)) || t('nav.jobProgress')
  useEffect(() => claimDocumentTitle(documentTitle(heading, isNativeApp())), [heading])

  useJobRoom(jobId)

  const invalidate = useCallback(() => {
    void queryClient.invalidateQueries({ queryKey })
  }, [queryClient, queryKey])

  useSocketEvent(
    'job_progress',
    useCallback(
      (data: JobProgressPayload) => {
        if (data.job_id === jobId) invalidate()
      },
      [jobId, invalidate],
    ),
  )

  useSocketEvent(
    'job_complete',
    useCallback(
      (data: JobCompletePayload) => {
        if (data.job_id === jobId) invalidate()
      },
      [jobId, invalidate],
    ),
  )

  useSocketEvent(
    'job_failed',
    useCallback(
      (data: JobFailedPayload) => {
        if (data.job_id !== jobId) return
        invalidate()
        if (hasNativeToast()) return
        toast.error(data.error?.trim() || t('job.failed'), {
          duration: Infinity,
          id: `job-failed-${data.job_id}`,
        })
      },
      [jobId, invalidate, t],
    ),
  )

  useSocketEvent(
    'job_cancelled',
    useCallback(
      (data: { job_id: string }) => {
        if (data.job_id === jobId) invalidate()
      },
      [jobId, invalidate],
    ),
  )

  const handleTransition = useCallback(
    (data: JobTransitionPayload) => {
      if (data.job_id === jobId) invalidate()
    },
    [jobId, invalidate],
  )

  useTransitionEvent('running', handleTransition)
  useTransitionEvent('awaiting_approval', handleTransition)
  useTransitionEvent('uploading', handleTransition)
  useTransitionEvent('completed', handleTransition)
  useTransitionEvent('expired', handleTransition)

  const handleCancel = useCallback(async () => {
    if (!jobId) return
    setCancelling(true)
    try {
      await api.cancelJob(jobId)
      toast.success(t('job.cancelled'))
      invalidate()
    } catch {
      toast.error(t('job.cancelFailed'))
    } finally {
      setCancelling(false)
    }
  }, [jobId, invalidate, t])

  const handleRetry = useCallback(async () => {
    if (!job) return
    setRetrying(true)
    try {
      const data = await api.retryJob({ url: job.url })
      toast.success(t('job.retryStarted'))
      appNavigate(`/jobs/${data.job_id}`)
    } catch (err) {
      toast.error(err instanceof Error ? err.message : t('job.retryFailed'))
    } finally {
      setRetrying(false)
    }
  }, [job, t])

  const is404 =
    isError &&
    error instanceof Error &&
    'status' in error &&
    (error as { status: number }).status === 404

  return (
    <div className="mx-auto w-full max-w-2xl px-4 py-8 space-y-6">
      {/* From the first frame, so route focus lands on it at once; the native title bar and the card show it. */}
      {isNativeApp() && <h1 className="sr-only">{heading}</h1>}
      <div className="flex items-center gap-2">
        <Button variant="ghost" size="sm" asChild>
          <AppLink to="/">
            <HomeIcon className="size-4" />
            {t('job.home')}
          </AppLink>
        </Button>
        <Button variant="ghost" size="sm" asChild>
          <AppLink to="/tasks">
            <ListChecksIcon className="size-4" />
            {t('nav.tasks')}
          </AppLink>
        </Button>
      </div>

      {isLoading && (
        <div className="space-y-3">
          <Skeleton className="h-6 w-48" />
          <Skeleton className="h-32 w-full rounded-xl" />
        </div>
      )}

      {is404 && (
        <Card>
          <CardHeader>
            <CardTitle>{t('job.notFound')}</CardTitle>
            <CardDescription>
              {t('job.notFoundBody')} <span className="font-mono text-xs" dir="ltr">{jobId}</span>{' '}
              <AppLink to="/" className="underline underline-offset-4 hover:text-foreground">
                {t('job.goHome')}
              </AppLink>
            </CardDescription>
          </CardHeader>
        </Card>
      )}

      {isError && !is404 && (
        <Card>
          <CardHeader>
            <CardTitle>{t('job.loadFailed')}</CardTitle>
            <CardDescription>{error instanceof Error ? error.message : t('job.unknownError')}</CardDescription>
          </CardHeader>
        </Card>
      )}

      {job && (
        <>
          <JobCard
            job={job}
            onCancel={
              cancelling
                ? undefined
                : async () => {
                    const confirmed = await confirm({
                      title: t('tasks.cancelTitle'),
                      message: t('tasks.cancelBody'),
                      confirmLabel: t('common.cancelJob'),
                      cancelLabel: t('tasks.keepRunning'),
                      destructive: true,
                    })
                    if (confirmed) await handleCancel()
                  }
            }
            onRetry={
              (job.status === 'failed' || job.status === 'expired') && !retrying
                ? () => {
                    void handleRetry()
                  }
                : undefined
            }
          />
          {confirmDialog}

          <p className="text-xs text-muted-foreground text-center">
            {t('job.created', { time: formatServerTime(job.created_at, i18n.language) })}
            {job.updated_at !== job.created_at && (
              <> &middot; {t('job.updated', { time: formatServerTime(job.updated_at, i18n.language) })}</>
            )}
          </p>
        </>
      )}
    </div>
  )
}
