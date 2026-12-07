import { useTranslation } from 'react-i18next'
import { useState, useEffect, useCallback, useMemo, useRef } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import {
  CheckIcon,
  XIcon,
  BanIcon,
  Trash2Icon,
  RefreshCwIcon,
  SearchIcon,
  MoreVerticalIcon,
  EyeIcon,
  UploadCloudIcon,
  RotateCcwIcon,
  ArrowUpIcon,
  ArrowDownIcon,
  InboxIcon,
  UtensilsIcon,
  BookIcon,
} from 'lucide-react'
import { api, ApiError } from '@/lib/api'
import { formatServerAge, formatServerTime } from '@/lib/date-format'
import { jobTitle } from '@/lib/job-title'
import { stageMessageText } from '@/lib/stage-message'
import { isolate, targetName } from '@/lib/target-name'
import { reuploadErrorMessage, reuploadTargets } from '@/lib/reupload-targets'
import { appNavigate } from '@/lib/native/navigation'
import { useSocketEvent } from '@/lib/socket'
import { useSession } from '@/hooks/use-session'
import type {
  Job,
  CombinedItem,
  PendingUpload,
  CandidateImage,
  BulkAction,
  HistoryEntry,
  RecipeData,
} from '@/types'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Badge } from '@/components/ui/badge'
import { Skeleton } from '@/components/ui/skeleton'
import { Progress } from '@/components/ui/progress'
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogDescription,
  DialogFooter,
} from '@/components/ui/dialog'
import { useNativeConfirm } from '@/components/ui/native-confirm'
import { NativeMenu } from '@/components/ui/native-menu'
import { ExternalLink } from '@/components/external-link'
import { RecipeView } from '@/components/recipe-view'
import { RecipeEditForm } from '@/components/recipe-edit-form'
import { ImagePicker } from '@/components/image-picker'
import { ScreenHeading } from '@/components/screen-heading'
import { cn } from '@/lib/utils'

// ===== Row model =====

type RowBucket = 'approval' | 'running' | 'queued' | 'done' | 'failed' | 'cancelled'
type RowKind = 'job' | 'history'

interface TaskRow {
  kind: RowKind
  key: string
  jobId: string | null
  historyId: number | null
  status: string
  bucket: RowBucket
  title: string
  url: string
  message: string
  error: string
  progress: number
  thumbnailData: string | null
  outputTarget: string | null
  pendingUploadId: string | null
  approvalExpiresAt: string
  queuePosition: number | null
  queuePriority: number
  createdAt: string
  updatedAt: string
  /** False on a read-only row: someone else's legacy history entry. */
  canManage: boolean
}

const TERMINAL_STATUSES = new Set(['success', 'completed', 'failed', 'cancelled', 'expired'])
/** Buckets of rows that stopped before finishing: they show no progress bar. */
const STOPPED_BUCKETS = new Set<RowBucket>(['failed', 'cancelled'])

const BUCKET_ORDER: Record<RowBucket, number> = {
  approval: 0,
  running: 1,
  queued: 2,
  done: 3,
  failed: 3,
  cancelled: 3,
}

const GROUP_LABEL: Record<RowBucket, string> = {
  approval: 'tasks.groups.approval',
  running: 'tasks.groups.active',
  queued: 'tasks.groups.active',
  done: 'tasks.groups.settled',
  failed: 'tasks.groups.settled',
  cancelled: 'tasks.groups.settled',
}

const STATUS_DISPLAY: Record<string, { label: string; variant: React.ComponentProps<typeof Badge>['variant']; className?: string }> = {
  queued:            { label: 'job.status.queued',          variant: 'secondary' },
  pending:           { label: 'job.status.queued',          variant: 'secondary' },
  running:           { label: 'tasks.status.processing',    variant: 'default' },
  downloading:       { label: 'tasks.status.downloading',   variant: 'default' },
  transcribing:      { label: 'tasks.status.transcribing',  variant: 'default' },
  extracting:        { label: 'tasks.status.extracting',    variant: 'default' },
  creating:          { label: 'tasks.status.creating',      variant: 'default' },
  processing:        { label: 'tasks.status.processing',    variant: 'default' },
  uploading:         { label: 'job.status.uploading',       variant: 'default' },
  awaiting_approval: { label: 'tasks.status.needsApproval', variant: 'outline', className: 'border-amber-500/50 bg-amber-500/10 text-amber-600 dark:text-amber-400' },
  success:           { label: 'tasks.status.done',          variant: 'outline', className: 'border-emerald-500/50 bg-emerald-500/10 text-emerald-600 dark:text-emerald-400' },
  completed:         { label: 'tasks.status.done',          variant: 'outline', className: 'border-emerald-500/50 bg-emerald-500/10 text-emerald-600 dark:text-emerald-400' },
  failed:            { label: 'job.status.failed',          variant: 'destructive' },
  cancelled:         { label: 'job.status.cancelled',       variant: 'outline' },
  expired:           { label: 'job.status.expired',         variant: 'outline' },
}

type FilterBucket = '' | 'approval' | 'running' | 'queued' | 'done' | 'failed' | 'cancelled'

// ===== Normalization =====

function hostOf(url: string): string {
  if (!url) return ''
  try { return new URL(url).hostname.replace(/^www\./, '') }
  catch { return '' }
}

function bucketOf(status: string): RowBucket {
  if (status === 'awaiting_approval') return 'approval'
  if (status === 'queued' || status === 'pending') return 'queued'
  if (status === 'success' || status === 'completed') return 'done'
  if (status === 'failed') return 'failed'
  if (status === 'cancelled' || status === 'expired') return 'cancelled'
  return 'running'
}

function tsOf(row: TaskRow): number {
  const t = Date.parse(String(row.updatedAt || row.createdAt || '').replace(' ', 'T'))
  return isNaN(t) ? 0 : t
}

type Translate = (key: string, options?: Record<string, string>) => string

function normalizeJob(t: Job, tr: Translate): TaskRow {
  return {
    kind: 'job',
    key: String(t.id),
    jobId: String(t.id),
    historyId: null,
    status: t.status,
    bucket: bucketOf(t.status),
    title: jobTitle(t, tr) || hostOf(t.url) || tr('job.untitled'),
    url: t.url || '',
    message: t.stage_message ? stageMessageText(t.stage_message, tr) : '',
    error: t.error_message || '',
    progress: t.progress || 0,
    thumbnailData: null,
    outputTarget: null,
    pendingUploadId: t.pending_upload_id ?? null,
    approvalExpiresAt: t.approval_expires_at ?? '',
    queuePosition: t.queue_position ?? null,
    queuePriority: t.queue_priority || 0,
    createdAt: t.created_at || '',
    updatedAt: t.updated_at || '',
    canManage: true,
  }
}

function normalizeHistory(r: CombinedItem, tr: Translate): TaskRow {
  return {
    kind: 'history',
    key: 'h' + r.id,
    jobId: r.job_id,
    historyId: r.id,
    status: r.status,
    bucket: bucketOf(r.status),
    title: jobTitle(r, tr) || hostOf(r.url) || tr('job.untitled'),
    url: r.url || '',
    message: '',
    error: r.error_message || '',
    progress: 0,
    thumbnailData: r.thumbnail_data || null,
    outputTarget: r.output_target || null,
    pendingUploadId: null,
    approvalExpiresAt: '',
    queuePosition: null,
    queuePriority: 0,
    createdAt: r.created_at || '',
    updatedAt: r.updated_at || r.created_at || '',
    canManage: r.can_manage,
  }
}

function mergeRows(jobs: Job[], recipes: CombinedItem[], tr: Translate): TaskRow[] {
  const byJobId = new Map(jobs.map((t) => [String(t.id), t]))

  const superseded = new Set(
    jobs
      .filter((t) => !TERMINAL_STATUSES.has(t.status) && t.retry_from_history_id != null)
      .map((t) => String(t.retry_from_history_id)),
  )

  const rows: TaskRow[] = []
  for (const r of recipes) {
    if (r.source_type !== 'history') continue
    const twinKey = r.job_id ? String(r.job_id) : null
    if (superseded.has(String(r.id))) {
      if (twinKey) byJobId.delete(twinKey)
      continue
    }
    if (twinKey) byJobId.delete(twinKey)
    rows.push(normalizeHistory(r, tr))
  }
  byJobId.forEach((t) => rows.push(normalizeJob(t, tr)))

  rows.sort((a, b) => {
    const wa = BUCKET_ORDER[a.bucket] ?? 9
    const wb = BUCKET_ORDER[b.bucket] ?? 9
    if (wa !== wb) return wa - wb
    return tsOf(b) - tsOf(a)
  })

  return rows
}

// ===== Status badge =====

function StatusBadge({ status }: { status: string }) {
  const { t } = useTranslation()
  const meta = STATUS_DISPLAY[status]
  return (
    <Badge variant={meta?.variant ?? 'outline'} className={meta?.className}>
      {meta ? t(meta.label) : status}
    </Badge>
  )
}

// ===== Approval gallery row =====

interface ApprovalGalleryProps {
  uploadId: string
  onTitleResolved: (title: string) => void
  selectedIndex: number
  onSelectIndex: (i: number) => void
  onUploadingChange: (busy: boolean) => void
}

/** Upload the user's own photo to a pending upload, refresh its choices, select it. */
function useOwnPhotoUpload(uploadId: string | null, select: (index: number) => void) {
  const queryClient = useQueryClient()
  return async (file: File) => {
    if (!uploadId) return
    const photo = await api.addPendingUploadImage(uploadId, file)
    await queryClient.invalidateQueries({ queryKey: ['pending-upload', uploadId] })
    select(photo.index)
  }
}

function ApprovalGallery({ uploadId, onTitleResolved, selectedIndex, onSelectIndex, onUploadingChange }: ApprovalGalleryProps) {
  const { t } = useTranslation()
  const { data } = useQuery<PendingUpload>({
    queryKey: ['pending-upload', uploadId],
    queryFn: () => api.getPendingUpload(uploadId),
    staleTime: 30000,
  })

  useEffect(() => {
    if (data?.recipe?.name) onTitleResolved(data.recipe.name)
  }, [data, onTitleResolved])

  const candidates: CandidateImage[] = useMemo(() => {
    if (!data) return []
    const list = (data.candidate_images || []).filter((c) => c.data)
    if (!list.length && data.image_data) {
      return [{ index: 0, data: data.image_data, path: '', is_best: true }]
    }
    return list
  }, [data])
  const uploadOwnPhoto = useOwnPhotoUpload(uploadId, onSelectIndex)

  const summaryBits: string[] = []
  if (data?.recipe) {
    const r = data.recipe
    const ingCount = (r.recipeIngredient?.length ?? 0) + (r.recipeIngredients?.length ?? 0)
    if (ingCount) summaryBits.push(t('tasks.ingredients', { count: ingCount }))
    if (r.recipeInstructions?.length) summaryBits.push(t('tasks.steps', { count: r.recipeInstructions.length }))
  }

  return (
    <div className="mt-2 space-y-2">
      {summaryBits.length > 0 && (
        <p className="text-xs text-muted-foreground">{summaryBits.join(' · ')}</p>
      )}
      <ImagePicker
        images={candidates}
        value={selectedIndex}
        onChange={onSelectIndex}
        onUpload={uploadOwnPhoto}
        onUploadingChange={onUploadingChange}
      />
    </div>
  )
}

// ===== Recipe detail modal =====

const REUPLOAD_ICONS: Record<string, React.ReactNode> = { tandoor: <UtensilsIcon />, mealie: <BookIcon /> }

/** One menu entry per configured target; product names stay untranslated. */
function reuploadItems(targets: string[], onPick: (target: string) => void) {
  return targets.map((target) => ({
    label: target === 'tandoor' ? 'Tandoor' : 'Mealie',
    icon: REUPLOAD_ICONS[target],
    onSelect: () => onPick(target),
  }))
}

interface RecipeModalProps {
  historyId: number | null
  onClose: () => void
  onDelete: (historyId: number) => void
}

function RecipeModal({ historyId, onClose, onDelete }: RecipeModalProps) {
  const { t, i18n } = useTranslation()
  const { data, isLoading } = useQuery<HistoryEntry>({
    queryKey: ['history-item', historyId],
    queryFn: () => api.getHistoryItem(historyId!),
    enabled: historyId !== null,
  })

  const [reuploadPending, setReuploadPending] = useState(false)

  const handleReupload = useCallback(async (target: string) => {
    if (!data) return
    setReuploadPending(true)
    try {
      await api.reuploadRecipe(data.id, target)
      toast.success(t('tasks.reuploaded', { target: targetName(target, t) }))
    } catch (err) {
      toast.error(reuploadErrorMessage(err, target, t))
    } finally {
      setReuploadPending(false)
    }
  }, [data, t])

  const { data: session } = useSession({ fresh: true })
  const targets = reuploadTargets(session)
  const canManage = data?.can_manage === true
  const canReupload = canManage && data?.status === 'success' && data.recipe_data != null && targets.length > 0

  return (
    <Dialog open={historyId !== null} onOpenChange={(open) => { if (!open) onClose() }}>
      <DialogContent className="sm:max-w-lg max-h-[90vh] overflow-hidden flex flex-col">
        <DialogHeader>
          <DialogTitle>
            {isLoading ? t('common.loading') : (data?.recipe_name || data?.video_title || t('tasks.detailTitle'))}
          </DialogTitle>
        </DialogHeader>

        {isLoading && (
          <div className="space-y-3 py-2">
            <Skeleton className="h-48 w-full rounded-lg" />
            <Skeleton className="h-4 w-3/4" />
            <Skeleton className="h-4 w-1/2" />
          </div>
        )}

        {!isLoading && data && (
          <div className="flex-1 overflow-y-auto space-y-3 pr-1">
            {data.thumbnail_data && (
              <img
                src={`data:image/jpeg;base64,${data.thumbnail_data}`}
                alt={data.recipe_name ?? t('tasks.imageAlt')}
                className="w-full rounded-lg object-cover max-h-48"
              />
            )}
            <div className="text-xs text-muted-foreground space-y-1">
              {/* An uploaded video's job URL is "upload:<token>", not a link. */}
              {/^https?:\/\//i.test(data.url ?? '') && (
                <p>
                  <ExternalLink
                    href={data.url}
                    rel="noreferrer"
                    className="underline underline-offset-2 hover:text-foreground"
                  >
                    {data.url}
                  </ExternalLink>
                </p>
              )}
              <p>{t('tasks.detailCreated', { time: formatServerTime(data.created_at, i18n.language) })}</p>
              {data.output_target && <p>{t('tasks.detailUploadedTo', { target: targetName(data.output_target, t) })}</p>}
            </div>
            {data.recipe_data && <RecipeView recipe={data.recipe_data} />}
          </div>
        )}

        <DialogFooter>
          {data && (
            <>
              {canManage && (
                <Button
                  variant="destructive"
                  size="sm"
                  onClick={() => onDelete(data.id)}
                >
                  <Trash2Icon />
                  {t('common.delete')}
                </Button>
              )}
              {canReupload && (
                <NativeMenu
                  align="end"
                  items={reuploadItems(targets, handleReupload)}
                >
                  <Button size="sm" disabled={reuploadPending}>
                    <UploadCloudIcon />
                    {t('tasks.reupload')}
                  </Button>
                </NativeMenu>
              )}
            </>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

interface ApprovalReviewDialogProps {
  uploadId: string | null
  initialImageIndex: number
  onClose: () => void
  onConfirmed: () => void
}

function ApprovalReviewDialog({
  uploadId,
  initialImageIndex,
  onClose,
  onConfirmed,
}: ApprovalReviewDialogProps) {
  const { t } = useTranslation()
  const { data, isLoading } = useQuery<PendingUpload>({
    queryKey: ['pending-upload', uploadId],
    queryFn: () => api.getPendingUpload(uploadId!),
    enabled: uploadId !== null,
  })
  const [selectedIndex, setSelectedIndex] = useState(initialImageIndex)
  const [recipe, setRecipe] = useState<RecipeData | null>(null)
  const [saving, setSaving] = useState(false)
  // Confirm waits for an own photo still uploading, or it would publish the old choice.
  const [photoUploading, setPhotoUploading] = useState(false)

  useEffect(() => {
    setSelectedIndex(initialImageIndex)
    setRecipe(null)
  }, [uploadId, initialImageIndex])

  useEffect(() => {
    if (data?.recipe && recipe === null) {
      setRecipe(structuredClone(data.recipe))
    }
  }, [data, recipe])

  const candidates: CandidateImage[] = useMemo(() => {
    if (!data) return []
    const list = (data.candidate_images || []).filter((c) => c.data)
    if (!list.length && data.image_data) {
      return [{ index: 0, data: data.image_data, path: '', is_best: true }]
    }
    return list
  }, [data])

  const uploadOwnPhoto = useOwnPhotoUpload(uploadId, setSelectedIndex)

  const handleConfirm = useCallback(async () => {
    if (!uploadId || !recipe || photoUploading) return
    setSaving(true)
    try {
      await api.confirmPendingUpload(uploadId, {
        selected_image_index: selectedIndex,
        recipe,
      })
      toast.success(t('tasks.approved'))
      onConfirmed()
    } catch (err) {
      toast.error(err instanceof Error ? err.message : t('tasks.approveFailed'))
    } finally {
      setSaving(false)
    }
  }, [uploadId, recipe, selectedIndex, photoUploading, onConfirmed, t])

  return (
    <Dialog open={uploadId !== null} onOpenChange={(open) => { if (!open) onClose() }}>
      <DialogContent className="flex max-h-[calc(100svh-1rem)] flex-col gap-4 overflow-y-auto overscroll-contain sm:max-w-2xl">
        <DialogHeader className="shrink-0 pe-8">
          <DialogTitle>{t('tasks.reviewTitle')}</DialogTitle>
          <DialogDescription>
            {data?.output_target
              ? t('tasks.reviewBodyTo', { target: targetName(data.output_target, t) })
              : t('tasks.reviewBody')}
          </DialogDescription>
        </DialogHeader>
        {isLoading && (
          <div className="space-y-3 py-2">
            <Skeleton className="h-24 w-full rounded-lg" />
            <Skeleton className="h-4 w-3/4" />
          </div>
        )}
        {!isLoading && recipe && (
          <div className="space-y-4">
            <ImagePicker
              images={candidates}
              value={selectedIndex}
              onChange={setSelectedIndex}
              onUpload={uploadOwnPhoto}
              onUploadingChange={setPhotoUploading}
            />
            <RecipeEditForm recipe={recipe} onChange={setRecipe} />
          </div>
        )}
        <DialogFooter className="sticky bottom-0 z-10 mb-0 shrink-0 bg-muted">
          <Button variant="outline" onClick={onClose} disabled={saving}>
            {t('common.cancel')}
          </Button>
          <Button onClick={() => void handleConfirm()} disabled={saving || !recipe || photoUploading}>
            {t('tasks.confirmUpload')}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

// ===== Task row =====

interface TaskRowProps {
  row: TaskRow
  selected: boolean
  onSelect: (key: string, checked: boolean) => void
  onReview: (uploadId: string, imageIndex: number) => void
  onReject: (uploadId: string) => void
  onRetry: (url: string, historyId: number) => void
  onCancelJob: (jobId: string) => void
  onPriorityShift: (jobId: string, delta: number) => void
  onViewRecipe: (historyId: number) => void
  onDeleteRow: (row: TaskRow) => void
  onReupload: (historyId: number, target: string) => void
  /** Configured targets the re-upload submenu offers; empty hides it. */
  reuploadTo: string[]
}

function TaskRowItem({
  row,
  selected,
  onSelect,
  onReview,
  onReject,
  onRetry,
  onCancelJob,
  onPriorityShift,
  onViewRecipe,
  onDeleteRow,
  onReupload,
  reuploadTo,
}: TaskRowProps) {
  const { t, i18n } = useTranslation()
  const isTerminal = TERMINAL_STATUSES.has(row.status)
  const isApproval = row.bucket === 'approval'
  const isQueued = row.bucket === 'queued'
  const isActive = row.status === 'running' || row.status === 'uploading'
  const isSuccess = row.kind === 'history' && row.status === 'success'
  const canManage = row.canManage

  const [selectedImageIndex, setSelectedImageIndex] = useState(0)
  const [photoUploading, setPhotoUploading] = useState(false)
  const [resolvedTitle, setResolvedTitle] = useState<string | null>(null)

  const displayTitle = resolvedTitle ?? row.title

  // The target gets a line of its own and wraps in full (at most three short names): on a phone the row's text column
  // is narrow, and in one truncated line with the age and host it was cut to "→ …". The host goes on the age line and
  // is the part that truncates.
  const target = row.bucket === 'done' && row.outputTarget
    ? t('tasks.rowTarget', { target: isolate(targetName(row.outputTarget, t)) })
    : ''
  const age = formatServerAge(row.updatedAt || row.createdAt, i18n.language)
  const host = row.bucket === 'done' ? hostOf(row.url) : ''
  // A cancelled, failed or expired job keeps the progress it reached; a bar stuck at 90% would read as still running.
  const showProgress = isActive || (row.kind === 'job' && row.progress > 0 && !STOPPED_BUCKETS.has(row.bucket))
  const handleRowClick = useCallback((e: React.MouseEvent) => {
    if ((e.target as HTMLElement).closest('input, button, [role="menuitem"], [role="menu"]')) return
    if (isSuccess) onViewRecipe(row.historyId!)
  }, [isSuccess, row.historyId, onViewRecipe])

  return (
    <div
      className={cn(
        'flex items-start gap-3 rounded-lg border bg-card px-3 py-3 transition-colors',
        isSuccess && 'cursor-pointer hover:bg-muted/50',
        isApproval && 'border-amber-500/30 bg-amber-500/5',
      )}
      onClick={handleRowClick}
    >
      {canManage ? (
        <input
          type="checkbox"
          aria-label={t('tasks.selectTask')}
          checked={selected}
          className="mt-1 shrink-0 accent-primary"
          onChange={(e) => onSelect(row.key, e.target.checked)}
        />
      ) : (
        <span className="mt-1 size-[13px] shrink-0" aria-hidden />
      )}

      {row.thumbnailData ? (
        <img
          src={`data:image/jpeg;base64,${row.thumbnailData}`}
          alt=""
          className="size-12 shrink-0 rounded-md object-cover"
        />
      ) : (
        <div className="size-12 shrink-0 rounded-md bg-muted" />
      )}

      <div className="min-w-0 flex-1 space-y-1">
        <div className="flex flex-wrap items-center gap-1.5">
          <StatusBadge status={row.status} />
          <span className="font-medium text-sm truncate max-w-xs">{displayTitle}</span>
          {isQueued && row.queuePosition != null && (
            <Badge variant="secondary" className="font-mono shrink-0">
              #{row.queuePosition}
            </Badge>
          )}
        </div>

        {isApproval && row.pendingUploadId && (
          <ApprovalGallery
            uploadId={row.pendingUploadId}
            onTitleResolved={setResolvedTitle}
            selectedIndex={selectedImageIndex}
            onSelectIndex={setSelectedImageIndex}
            onUploadingChange={setPhotoUploading}
          />
        )}

        {showProgress && (
          <div className="flex items-center gap-2">
            <Progress value={row.progress} className="h-1.5 flex-1" aria-label={t('nav.jobProgress')} />
            <span className="font-mono text-xs tabular-nums text-muted-foreground shrink-0">
              {row.progress}%
            </span>
          </div>
        )}

        {target && (
          <p className="text-xs text-muted-foreground break-words" data-testid="task-row-target">
            {target}
          </p>
        )}

        {(age || host) && (
          <p className="flex flex-wrap gap-x-3 text-xs text-muted-foreground font-mono whitespace-nowrap">
            {age && <span>{age}</span>}
            {/* When it does not fit beside the age it wraps to its own line. Its own LTR span, so in Hebrew too the
                start of the hostname shows and the end is what truncates. */}
            {host && <span dir="ltr" className="min-w-0 max-w-full truncate" data-testid="task-row-host">{host}</span>}
          </p>
        )}

        {(row.status === 'failed' || row.status === 'expired') && row.error && (
          <p className="text-xs text-destructive whitespace-pre-wrap break-words">{row.error}</p>
        )}
        {(row.status === 'failed' || row.status === 'expired') && (
          <p className="text-xs text-muted-foreground">
            {t('job.reportHint', { flag: 'LOG_LEVEL=debug' })}
          </p>
        )}
      </div>

      {/* On a phone Retry and View are icon-only (the label stays for screen readers), so the text column keeps the
          width the target and title need; the row itself and its menu also open the recipe. */}
      <div className="flex shrink-0 items-center gap-1" onClick={(e) => e.stopPropagation()}>
        {isApproval && row.pendingUploadId && (
          <Button
            size="sm"
            disabled={photoUploading}
            onClick={() => onReview(row.pendingUploadId!, selectedImageIndex)}
          >
            <CheckIcon />
            {t('tasks.approve')}
          </Button>
        )}
        {canManage && (row.status === 'failed' || row.status === 'expired') && (
          <Button
            size="sm"
            variant="secondary"
            onClick={() => {
              if (row.kind === 'history' && row.historyId != null) {
                onRetry(row.url, row.historyId)
              } else if (row.jobId) {
                onRetry(row.url, 0)
              }
            }}
          >
            <RotateCcwIcon />
            <span className="max-sm:sr-only">{t('job.retry')}</span>
          </Button>
        )}
        {isSuccess && (
          <Button
            size="sm"
            variant="secondary"
            onClick={() => onViewRecipe(row.historyId!)}
          >
            <EyeIcon />
            <span className="max-sm:sr-only">{t('tasks.view')}</span>
          </Button>
        )}

        <NativeMenu
          align="end"
          items={[
            isSuccess && { label: t('tasks.viewRecipe'), icon: <EyeIcon />, onSelect: () => onViewRecipe(row.historyId!) },
            isSuccess && canManage && reuploadTo.length > 0 && {
              label: t('tasks.reupload'),
              icon: <UploadCloudIcon />,
              items: reuploadItems(reuploadTo, (target) => onReupload(row.historyId!, target)),
            },
            isApproval && !!row.pendingUploadId && {
              label: t('tasks.reject'),
              icon: <XIcon />,
              destructive: true,
              onSelect: () => onReject(row.pendingUploadId!),
            },
            isQueued && !!row.jobId && { label: t('tasks.moveEarlier'), icon: <ArrowUpIcon />, onSelect: () => onPriorityShift(row.jobId!, +1) },
            isQueued && !!row.jobId && { label: t('tasks.moveLater'), icon: <ArrowDownIcon />, onSelect: () => onPriorityShift(row.jobId!, -1) },
            !isTerminal && !isApproval && !!row.jobId && 'separator',
            !isTerminal && !isApproval && !!row.jobId && {
              label: t('common.cancelJob'),
              icon: <BanIcon />,
              destructive: true,
              onSelect: () => onCancelJob(row.jobId!),
            },
            isTerminal && canManage && 'separator',
            isTerminal && canManage && { label: t('common.delete'), icon: <Trash2Icon />, destructive: true, onSelect: () => onDeleteRow(row) },
          ]}
        >
          <Button
            variant="ghost"
            size="icon-sm"
            className={cn(!canManage && !isSuccess && 'invisible')}
          >
            <MoreVerticalIcon />
            <span className="sr-only">{t('common.more')}</span>
          </Button>
        </NativeMenu>
      </div>
    </div>
  )
}

// ===== Skeleton loading rows =====

function RowSkeleton() {
  return (
    <div className="flex items-start gap-3 rounded-lg border bg-card px-3 py-3">
      <Skeleton className="mt-1 size-4 rounded shrink-0" />
      <Skeleton className="size-12 rounded-md shrink-0" />
      <div className="flex-1 space-y-2">
        <div className="flex gap-2">
          <Skeleton className="h-5 w-20 rounded-full" />
          <Skeleton className="h-5 w-40" />
        </div>
        <Skeleton className="h-3 w-48" />
      </div>
    </div>
  )
}

// ===== Group header =====

function GroupHeader({ label, count }: { label: string; count: number }) {
  const { t } = useTranslation()
  return (
    <div className="flex items-center gap-2 pt-2 pb-1 first:pt-0">
      <span className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
        {t(label)}
      </span>
      <span className="text-xs text-muted-foreground tabular-nums">{count}</span>
      <div className="flex-1 h-px bg-border" />
    </div>
  )
}

// ===== Main page =====

const FILTER_OPTIONS: { value: FilterBucket; label: string }[] = [
  { value: '', label: 'tasks.filters.all' },
  { value: 'approval', label: 'tasks.filters.approval' },
  { value: 'running', label: 'job.status.running' },
  { value: 'queued', label: 'job.status.queued' },
  { value: 'done', label: 'tasks.filters.done' },
  { value: 'failed', label: 'tasks.filters.failed' },
  { value: 'cancelled', label: 'tasks.filters.cancelled' },
]

export function TasksPage() {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const { data: session } = useSession({ fresh: true })
  const reuploadTo = useMemo(() => reuploadTargets(session), [session])

  const [search, setSearch] = useState('')
  const [filter, setFilter] = useState<FilterBucket>('')
  const [selected, setSelected] = useState<Set<string>>(new Set())
  const [confirm, confirmDialog] = useNativeConfirm()
  const [recipeModalId, setRecipeModalId] = useState<number | null>(null)
  const [deleteAfterCloseId, setDeleteAfterCloseId] = useState<number | null>(null)
  const [reviewState, setReviewState] = useState<{
    uploadId: string
    imageIndex: number
  } | null>(null)

  const scope = session?.is_admin ? 'all' : 'mine'

  const { data: tasksData, isLoading: tasksLoading } = useQuery({
    queryKey: ['tasks', scope],
    queryFn: () => api.listTasks({ state: 'all', scope, limit: 300 }),
    refetchInterval: 15000,
  })

  const { data: recipesData, isLoading: recipesLoading } = useQuery({
    queryKey: ['recipes'],
    queryFn: () => api.getRecipes({ limit: 300 }),
    refetchInterval: 15000,
  })

  const isLoading = tasksLoading || recipesLoading

  const rows = useMemo<TaskRow[]>(() => {
    if (!tasksData || !recipesData) return []
    return mergeRows(tasksData.tasks || [], recipesData.items || [], t)
  }, [tasksData, recipesData, t])

  const counts = tasksData?.counts ?? {}

  const invalidate = useCallback(() => {
    void queryClient.invalidateQueries({ queryKey: ['tasks'] })
    void queryClient.invalidateQueries({ queryKey: ['recipes'] })
  }, [queryClient])

  const socketInvalidate = useCallback(() => {
    void queryClient.invalidateQueries({ queryKey: ['tasks'] })
    void queryClient.invalidateQueries({ queryKey: ['recipes'] })
  }, [queryClient])

  useSocketEvent('job_progress', socketInvalidate)
  useSocketEvent('job_complete', socketInvalidate)
  useSocketEvent('job_failed', socketInvalidate)
  useSocketEvent('job_cancelled', socketInvalidate)
  useSocketEvent('approval_confirmed', socketInvalidate)
  useSocketEvent('approval_rejected', socketInvalidate)
  useSocketEvent('approvals_updated', socketInvalidate)

  const visibleRows = useMemo(() => {
    const q = search.trim().toLowerCase()
    return rows.filter((r) => {
      if (filter && r.bucket !== filter) return false
      if (!q) return true
      return r.title.toLowerCase().includes(q) || r.url.toLowerCase().includes(q)
    })
  }, [rows, filter, search])

  const grouped = useMemo(() => {
    const groups: { label: string; rows: TaskRow[] }[] = []
    let current: { label: string; rows: TaskRow[] } | null = null
    for (const row of visibleRows) {
      const label = GROUP_LABEL[row.bucket]
      if (!current || current.label !== label) {
        current = { label, rows: [] }
        groups.push(current)
      }
      current.rows.push(row)
    }
    return groups
  }, [visibleRows])

  const handleSelect = useCallback((key: string, checked: boolean) => {
    setSelected((prev) => {
      const next = new Set(prev)
      if (checked) next.add(key)
      else next.delete(key)
      return next
    })
  }, [])

  const selectableRows = useMemo(() => visibleRows.filter((r) => r.canManage), [visibleRows])

  const handleSelectAll = useCallback((checked: boolean) => {
    if (checked) {
      setSelected(new Set(selectableRows.map((r) => r.key)))
    } else {
      setSelected(new Set())
    }
  }, [selectableRows])

  const rowByKey = useCallback((key: string) => rows.find((r) => r.key === key) ?? null, [rows])

  const selectedRows = useMemo(
    () => Array.from(selected).map((k) => rowByKey(k)).filter((r): r is TaskRow => r !== null),
    [selected, rowByKey],
  )

  const hasApproval = selectedRows.some((r) => r.bucket === 'approval')
  const hasCancellable = selectedRows.some(
    (r) => !TERMINAL_STATUSES.has(r.status) && r.bucket !== 'approval',
  )

  const handleReview = useCallback((uploadId: string, imageIndex: number) => {
    setReviewState({ uploadId, imageIndex })
  }, [])

  const handleReject = useCallback(async (uploadId: string) => {
    const confirmed = await confirm({
      title: t('tasks.rejectTitle'),
      message: t('tasks.rejectBody'),
      confirmLabel: t('tasks.reject'),
      destructive: true,
    })
    if (!confirmed) return
    try {
      await api.cancelPendingUpload(uploadId)
      toast.success(t('tasks.rejected'))
      invalidate()
    } catch (err) {
      toast.error(err instanceof Error ? err.message : t('tasks.rejectFailed'))
    }
  }, [confirm, invalidate, t])

  const handleCancelJob = useCallback(async (jobId: string) => {
    const confirmed = await confirm({
      title: t('tasks.cancelTitle'),
      message: t('tasks.cancelBody'),
      confirmLabel: t('common.cancelJob'),
      cancelLabel: t('tasks.keepRunning'),
      destructive: true,
    })
    if (!confirmed) return
    try {
      await api.cancelJob(jobId)
      invalidate()
    } catch (err) {
      toast.error(err instanceof Error ? err.message : t('tasks.cancelFailed'))
    }
  }, [confirm, invalidate, t])

  const handlePriorityShift = useCallback(async (jobId: string, delta: number) => {
    const row = rows.find((r) => r.jobId === jobId)
    const current = Number(row?.queuePriority ?? 0)
    try {
      await api.setJobPriority(jobId, current + delta)
      invalidate()
    } catch (err) {
      toast.error(err instanceof Error ? err.message : t('tasks.priorityFailed'))
    }
  }, [rows, invalidate, t])

  const handleRetry = useCallback(async (url: string, historyId: number) => {
    try {
      const data = await api.retryJob({ url, history_id: historyId || undefined })
      toast.success(t('job.retryStarted'))
      appNavigate(`/jobs/${data.job_id}`)
    } catch (err) {
      toast.error(err instanceof Error ? err.message : t('job.retryFailed'))
    }
  }, [t])

  const handleReupload = useCallback(async (historyId: number, target: string) => {
    try {
      await api.reuploadRecipe(historyId, target)
      toast.success(t('tasks.reuploaded', { target: targetName(target, t) }))
    } catch (err) {
      toast.error(reuploadErrorMessage(err, target, t))
    }
  }, [t])

  const handleDeleteRow = useCallback(async (row: TaskRow) => {
    try {
      if (row.kind === 'history' && row.historyId != null) {
        await api.deleteHistoryItem(row.historyId)
      } else if (row.jobId) {
        await api.deleteJobEntry(row.jobId)
      }
      toast.success(t('tasks.deleted'))
      invalidate()
    } catch (err) {
      if (err instanceof ApiError && err.code === 'task_active') {
        toast.error(t('tasks.deleteActive'))
      } else {
        toast.error(err instanceof Error ? err.message : t('tasks.deleteFailed'))
      }
    }
  }, [invalidate, t])

  const confirmDeleteRow = useCallback(async (row: TaskRow) => {
    const confirmed = await confirm({
      title: t('tasks.deleteTitle'),
      message: t('tasks.cannotUndo'),
      confirmLabel: t('common.delete'),
      destructive: true,
    })
    if (confirmed) await handleDeleteRow(row)
  }, [confirm, handleDeleteRow, t])

  const handleBulkAction = useCallback(async (action: BulkAction) => {
    const ids = Array.from(selected).filter((k) => !k.startsWith('h'))
    if (!ids.length) return
    try {
      const res = await api.bulkTaskAction(action, ids)
      toast.success(t(`tasks.bulkResult.${action}`, { succeeded: res.succeeded, failed: res.failed }))
      setSelected(new Set())
      invalidate()
    } catch (err) {
      toast.error(err instanceof Error ? err.message : t('tasks.bulkFailed'))
    }
  }, [selected, invalidate, t])

  const handleBulkDelete = useCallback(async () => {
    const historyIds: number[] = []
    const jobIds: string[] = []
    selected.forEach((key) => {
      if (key.startsWith('h')) historyIds.push(parseInt(key.slice(1), 10))
      else jobIds.push(key)
    })
    if (!historyIds.length && !jobIds.length) return
    try {
      const data = await api.bulkDelete({ history_ids: historyIds, job_ids: jobIds })
      toast.success(t('tasks.bulkDeleted', { count: data.deleted_count }))
      setSelected(new Set())
      invalidate()
    } catch (err) {
      toast.error(err instanceof Error ? err.message : t('tasks.bulkDeleteFailed'))
    }
  }, [selected, invalidate, t])

  const handleRecipeDelete = useCallback((historyId: number) => {
    setDeleteAfterCloseId(historyId)
    setRecipeModalId(null)
  }, [])

  const prevRecipeModalId = useRef<number | null>(null)
  useEffect(() => {
    if (prevRecipeModalId.current !== null && recipeModalId === null && deleteAfterCloseId !== null) {
      const row = rows.find((r) => r.historyId === deleteAfterCloseId) ?? null
      if (row) void confirmDeleteRow(row)
      setDeleteAfterCloseId(null)
    }
    prevRecipeModalId.current = recipeModalId
  }, [recipeModalId, deleteAfterCloseId, rows, confirmDeleteRow])

  const allVisibleSelected = selectableRows.length > 0 && selectableRows.every((r) => selected.has(r.key))
  const someVisibleSelected = selectableRows.some((r) => selected.has(r.key))

  const approvalCount = counts['awaiting_approval'] ?? 0

  // Radio-group keys: arrows (mirrored in RTL) move the selection and focus, Home and End jump to the ends.
  const moveFilter = (e: React.KeyboardEvent<HTMLDivElement>) => {
    const rtl = getComputedStyle(e.currentTarget).direction === 'rtl'
    const steps: Record<string, number> = { ArrowDown: 1, ArrowUp: -1, ArrowRight: rtl ? -1 : 1, ArrowLeft: rtl ? 1 : -1 }
    const at = FILTER_OPTIONS.findIndex((o) => o.value === filter)
    const last = FILTER_OPTIONS.length - 1
    const next = e.key === 'Home' ? 0 : e.key === 'End' ? last : e.key in steps ? (at + steps[e.key] + last + 1) % (last + 1) : -1
    if (next < 0) return
    e.preventDefault()
    const value = FILTER_OPTIONS[next].value
    setFilter(value)
    e.currentTarget.querySelector<HTMLElement>(`[data-filter="${value}"]`)?.focus()
  }

  return (
    <div className="flex flex-col gap-4 p-4 sm:p-6">
      <div>
        <ScreenHeading className="text-xl font-semibold">{t('nav.tasks')}</ScreenHeading>
        <p className="text-sm text-muted-foreground">
          {t('tasks.subtitle')}
        </p>
      </div>

      <div className="flex flex-wrap items-center gap-2">
        <div className="relative flex-1 min-w-48">
          <SearchIcon className="absolute start-2.5 top-1/2 -translate-y-1/2 size-4 text-muted-foreground pointer-events-none" />
          <Input
            aria-label={t('tasks.searchLabel')}
            placeholder={t('tasks.search')}
            enterKeyHint="search"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            className="ps-8"
          />
        </div>

        <div className="flex flex-wrap gap-1" role="radiogroup" aria-label={t('tasks.filterLabel')} onKeyDown={moveFilter}>
          {FILTER_OPTIONS.map((opt) => (
            <Button
              key={opt.value}
              size="sm"
              role="radio"
              aria-checked={filter === opt.value}
              tabIndex={filter === opt.value ? 0 : -1}
              data-filter={opt.value}
              variant={filter === opt.value ? 'default' : 'outline'}
              onClick={() => setFilter(opt.value)}
              className="relative"
            >
              {t(opt.label)}
              {opt.value === 'approval' && approvalCount > 0 && (
                <span className="ml-1 rounded-full bg-amber-500 px-1 text-xs text-white">
                  {approvalCount}
                </span>
              )}
            </Button>
          ))}
        </div>

        {selectableRows.length > 0 && (
          <label className="flex items-center gap-1.5 text-sm cursor-pointer select-none">
            <input
              type="checkbox"
              checked={allVisibleSelected}
              ref={(el) => {
                if (el) el.indeterminate = someVisibleSelected && !allVisibleSelected
              }}
              onChange={(e) => handleSelectAll(e.target.checked)}
              className="accent-primary"
            />
            {t('tasks.selectAll')}
          </label>
        )}

        <Button size="sm" variant="outline" onClick={invalidate}>
          <RefreshCwIcon />
          {t('tasks.refresh')}
        </Button>
      </div>

      {selected.size > 0 && (
        <div className="flex flex-wrap items-center gap-2 rounded-lg border bg-muted/50 px-3 py-2">
          <span className="text-sm font-medium">{t('tasks.selected', { count: selected.size })}</span>
          {hasApproval && (
            <Button size="sm" onClick={() => void handleBulkAction('approve')}>
              <CheckIcon />
              {t('tasks.approve')}
            </Button>
          )}
          {hasApproval && (
            <Button size="sm" variant="destructive" onClick={() => void handleBulkAction('reject')}>
              <XIcon />
              {t('tasks.reject')}
            </Button>
          )}
          {hasCancellable && (
            <Button size="sm" variant="secondary" onClick={() => void handleBulkAction('cancel')}>
              <BanIcon />
              {t('tasks.cancelJobs')}
            </Button>
          )}
          <Button
            size="sm"
            variant="destructive"
            onClick={async () => {
              const confirmed = await confirm({
                title: t('tasks.bulkDeleteTitle', { count: selected.size }),
                message: t('tasks.cannotUndo'),
                confirmLabel: t('tasks.deleteSelected', { count: selected.size }),
                destructive: true,
              })
              if (confirmed) void handleBulkDelete()
            }}
          >
            <Trash2Icon />
            {t('common.delete')}
          </Button>
        </div>
      )}

      <div className="space-y-1">
        {isLoading && rows.length === 0 && (
          <div className="space-y-2">
            {Array.from({ length: 4 }).map((_, i) => (
              <RowSkeleton key={i} />
            ))}
          </div>
        )}

        {!isLoading && visibleRows.length === 0 && (
          <div className="flex flex-col items-center gap-2 py-16 text-muted-foreground">
            <InboxIcon className="size-10 opacity-40" />
            <p className="text-sm">
              {rows.length > 0
                ? t('tasks.noMatch')
                : t('tasks.empty')}
            </p>
          </div>
        )}

        {grouped.map((group) => (
          <div key={group.label} className="space-y-1">
            <GroupHeader label={group.label} count={group.rows.length} />
            {group.rows.map((row) => (
              <TaskRowItem
                key={row.key}
                row={row}
                selected={selected.has(row.key)}
                onSelect={handleSelect}
                onReview={handleReview}
                onReject={handleReject}
                onRetry={handleRetry}
                onCancelJob={handleCancelJob}
                onPriorityShift={handlePriorityShift}
                onViewRecipe={setRecipeModalId}
                onDeleteRow={confirmDeleteRow}
                onReupload={handleReupload}
                reuploadTo={reuploadTo}
              />
            ))}
          </div>
        ))}
      </div>

      <RecipeModal
        historyId={recipeModalId}
        onClose={() => setRecipeModalId(null)}
        onDelete={handleRecipeDelete}
      />

      <ApprovalReviewDialog
        uploadId={reviewState?.uploadId ?? null}
        initialImageIndex={reviewState?.imageIndex ?? 0}
        onClose={() => setReviewState(null)}
        onConfirmed={() => {
          setReviewState(null)
          invalidate()
        }}
      />

      {confirmDialog}
    </div>
  )
}
