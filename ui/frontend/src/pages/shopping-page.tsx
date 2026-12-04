import { useCallback, useEffect, useMemo, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import {
  Archive, ChevronDown, CloudOff, MoreHorizontal, Pencil, Plus, Share2, ShoppingBasket, Trash2,
} from 'lucide-react'
import { toast } from 'sonner'

import { ApiError } from '@/lib/api'
import { kitchen, type ShoppingItem, type ShoppingPayload } from '@/lib/kitchen'
import { formatAmount } from '@/lib/kitchen-format'
import { platform } from '@/lib/platform'
import { scopedKey } from '@/lib/offline-cache'
import { shoppingListText } from '@/lib/shopping-text'
import { listName } from '@/lib/shopping-list-name'
import { applyQueue, nowIso, type QueuedOp } from '@/lib/shopping-queue'
import { cn } from '@/lib/utils'
import { AppLink } from '@/components/app-link'
import { useOfflineScope } from '@/hooks/use-offline-scope'
import { useOutboxOps, useShoppingOutbox } from '@/hooks/use-shopping-outbox'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { useNativeConfirm } from '@/components/ui/native-confirm'
import { NativeMenu } from '@/components/ui/native-menu'
import { NativeSelect } from '@/components/ui/native-select'
import { Checkbox, EmptyState, PageHeader, errorText } from '@/components/kitchen/bits'

const LIST_KEY = 'shopping:list'

function readListId(scope: string | null): number | null {
  try {
    return scope ? Number(localStorage.getItem(scopedKey(scope, LIST_KEY))) || null : null
  } catch {
    return null
  }
}

function rememberListId(scope: string | null, id: number): void {
  try {
    if (scope) localStorage.setItem(scopedKey(scope, LIST_KEY), String(id))
  } catch {
    // Storage refused: the list choice just lasts until the next load.
  }
}

function isNetworkError(err: unknown) {
  return !(err instanceof ApiError)
}

/** Edits go through the signed-in user's outbox, so the list keeps working offline. */
function useShoppingQueue(onSynced: () => void) {
  const { t } = useTranslation()
  const outbox = useShoppingOutbox()
  const queue = useOutboxOps(outbox)

  const flush = useCallback(async () => {
    const outcome = await outbox?.flush()
    if (!outcome || outcome === 'held') return
    if ('refused' in outcome) toast.error(errorText(outcome.refused))
    else if (outcome.stale) toast.info(t('shopping.staleEdits', { count: outcome.stale }))
    onSynced()
  }, [outbox, onSynced, t])

  useEffect(() => {
    if (!outbox) return
    void flush()
    const onOnline = () => void flush()
    window.addEventListener('online', onOnline)
    const id = setInterval(() => { if (outbox.ops.length && navigator.onLine) void flush() }, 15000)
    return () => {
      window.removeEventListener('online', onOnline)
      clearInterval(id)
    }
  }, [outbox, flush])

  const push = async (op: QueuedOp | null) => {
    if (!op || !outbox || !(await outbox.push(op))) {
      toast.error(t('shopping.notSaved'))
      return
    }
    void flush()
  }

  return {
    queue,
    ready: outbox !== null,
    update: (id: number, patch: Record<string, unknown>) => push({ op: 'update', id, patch, client_ts: nowIso() }),
    remove: (id: number) => push({ op: 'delete', id, client_ts: nowIso() }),
    add: (listId: number, food: string) =>
      push(outbox && { op: 'add', temp_id: outbox.nextTempId(), list_id: listId, food, client_ts: nowIso() }),
  }
}

function ItemRow({ item, aisles, onUpdate, onRemove, disabled }: {
  item: ShoppingItem
  aisles: string[]
  onUpdate: (patch: Record<string, unknown>) => void
  onRemove: () => void
  /** Until the server has said whose list this is, there is nowhere to queue an edit. */
  disabled: boolean
}) {
  const { t } = useTranslation()
  const amount = formatAmount(item.quantity, item.unit)
  return (
    <li className="group flex items-center gap-3 px-3 py-2">
      <Checkbox
        checked={item.checked}
        onChange={(v) => {
          if (v) void platform.haptic.play('light')
          onUpdate({ checked: v })
        }}
        label={item.food}
        className="size-5"
        disabled={disabled}
      />
      <div className={cn('min-w-0 flex-1', item.checked && 'text-muted-foreground line-through')}>
        <p className="leading-tight" dir="auto">
          {amount && <span className="font-semibold tabular-nums">{amount}{item.unit ? ` ${item.unit}` : ''} </span>}
          {item.food}
        </p>
        {(item.note || item.sources.length > 0) && (
          <p className="truncate text-xs text-muted-foreground" dir="auto">
            {[item.note, item.sources.map((s) => s.name).join(', ')].filter(Boolean).join(' · ')}
          </p>
        )}
      </div>
      <NativeMenu
        align="end"
        items={[
          {
            label: t('shopping.moveAisle'),
            items: aisles.map((a) => ({ label: t(`aisles.${a}`), checked: a === item.aisle, radio: true, onSelect: () => onUpdate({ aisle: a }) })),
          },
          { label: item.excluded ? t('shopping.needAnyway') : t('shopping.haveIt'), onSelect: () => onUpdate({ excluded: !item.excluded }) },
          'separator',
          { label: t('common.delete'), icon: <Trash2 />, destructive: true, onSelect: onRemove },
        ]}
      >
        <Button size="icon-xs" variant="ghost" className="opacity-50 group-hover:opacity-100" aria-label={t('common.more')}><MoreHorizontal /></Button>
      </NativeMenu>
    </li>
  )
}

export function ShoppingPage() {
  const { t } = useTranslation()
  const qc = useQueryClient()
  const { scope, store } = useOfflineScope()
  const [picked, setListId] = useState<number | null>(null)
  const listId = picked ?? readListId(scope)
  const [offline, setOffline] = useState(!navigator.onLine)
  const [quick, setQuick] = useState('')
  const [showExcluded, setShowExcluded] = useState(false)
  const [renaming, setRenaming] = useState<{ id: number | null; name: string } | null>(null)
  const [confirm, confirmDialog] = useNativeConfirm()

  useEffect(() => {
    const on = () => setOffline(false)
    const off = () => setOffline(true)
    window.addEventListener('online', on)
    window.addEventListener('offline', off)
    return () => { window.removeEventListener('online', on); window.removeEventListener('offline', off) }
  }, [])

  const { data: lists } = useQuery({ queryKey: ['kitchen', 'shopping', 'lists'], queryFn: kitchen.shoppingLists })
  const activeId = listId && lists?.lists.some((l) => l.id === listId) ? listId : lists?.lists[0]?.id ?? listId ?? undefined
  const cacheName = `shopping:payload:${activeId ?? 'default'}`

  const { data: payload, isLoading } = useQuery({
    queryKey: ['kitchen', 'shopping', 'items', activeId ?? 'default'],
    queryFn: async (): Promise<ShoppingPayload> => {
      try {
        const fresh = await kitchen.shopping(activeId)
        // A copy for offline use; a refused or failed write only means there is none.
        store?.write(cacheName, fresh).catch(() => false)
        setOffline(false)
        return fresh
      } catch (err) {
        const cached = await store?.read<ShoppingPayload>(cacheName)
        if (cached && isNetworkError(err)) {
          setOffline(true)
          return cached
        }
        throw err
      }
    },
  })

  const refresh = useCallback(() => {
    void qc.invalidateQueries({ queryKey: ['kitchen', 'shopping'] })
  }, [qc])
  const q = useShoppingQueue(refresh)
  const view = useMemo(() => (payload ? applyQueue(payload, q.queue) : null), [payload, q.queue])

  const selectList = (id: number) => {
    rememberListId(scope, id)
    setListId(id)
  }

  const quickAdd = () => {
    const text = quick.trim()
    if (!text || !view) return
    q.add(view.list_id, text)
    setQuick('')
  }

  const openCount = view?.groups.reduce((n, g) => n + g.items.length, 0) ?? 0
  const activeName = listName(lists?.lists.find((l) => l.id === activeId)?.name ?? '', t('shopping.title'))

  const shareList = async () => {
    if (!view) return
    const title = activeName || t('shopping.title')
    const text = shoppingListText(view.groups, { title, aisle: (a) => t(`aisles.${a}`) })
    if (!text) return
    try {
      if (await platform.shareText({ text, title, url: '/shopping' }) === 'copied') toast.success(t('shopping.listCopied'))
    } catch {
      toast.error(t('shopping.shareListFailed'))
    }
  }

  return (
    <div className="mx-auto max-w-3xl">
      <PageHeader
        title={t('shopping.title')}
        description={view ? t('shopping.remaining', { count: openCount }) : undefined}
        actions={
          <>
            {lists && (
              <NativeSelect
                value={activeId ? String(activeId) : undefined}
                onValueChange={(v) => selectList(Number(v))}
                className="w-44"
                aria-label={t('shopping.list')}
                options={lists.lists.map((l) => ({ value: String(l.id), label: `${listName(l.name, t('shopping.title'))}${l.open_items ? ` (${l.open_items})` : ''}` }))}
              />
            )}
            <Button variant="outline" size="sm" onClick={() => void shareList()} disabled={!openCount}>
              <Share2 className="size-4" />{t('shopping.shareList')}
            </Button>
            <NativeMenu
              align="end"
              title={t('shopping.lists')}
              items={[
                { label: t('shopping.newList'), icon: <Plus />, onSelect: () => setRenaming({ id: null, name: '' }) },
                !!activeId && {
                  label: t('shopping.renameList'),
                  icon: <Pencil />,
                  onSelect: () => setRenaming({ id: activeId, name: lists?.lists.find((l) => l.id === activeId)?.name ?? '' }),
                },
                !!activeId && (lists?.lists.length ?? 0) > 1 && {
                  label: t('shopping.deleteList'),
                  icon: <Trash2 />,
                  destructive: true,
                  onSelect: async () => {
                    const confirmed = await confirm({
                      title: t('shopping.deleteListTitle', { name: activeName }),
                      message: t('shopping.deleteListBody'),
                      confirmLabel: t('shopping.deleteList'),
                      destructive: true,
                    })
                    if (!confirmed) return
                    try {
                      await kitchen.deleteShoppingList(activeId)
                      setListId(null)
                      refresh()
                    } catch (err) {
                      toast.error(errorText(err))
                    }
                  },
                },
                'separator',
                !!activeId && {
                  label: t('shopping.clearAll'),
                  icon: <Trash2 />,
                  onSelect: async () => {
                    const confirmed = await confirm({
                      title: t('shopping.clearAllTitle', { name: activeName }),
                      message: t('shopping.clearAllBody'),
                      confirmLabel: t('shopping.clearAll'),
                      destructive: true,
                    })
                    if (!confirmed) return
                    try {
                      await kitchen.clearShopping(activeId, true)
                      refresh()
                    } catch (err) {
                      toast.error(errorText(err))
                    }
                  },
                },
              ]}
            >
              <Button variant="outline" size="icon-sm" aria-label={t('common.more')}><MoreHorizontal /></Button>
            </NativeMenu>
          </>
        }
      />

      {(offline || q.queue.length > 0) && (
        <div className="mb-3 flex items-center gap-2 rounded-lg border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-sm">
          <CloudOff className="size-4" />
          {offline ? t('shopping.offline') : t('shopping.syncing')}
          {q.queue.length > 0 && <Badge variant="outline" className="ms-auto">{t('shopping.pending', { count: q.queue.length })}</Badge>}
        </div>
      )}

      <form className="mb-4 flex gap-2" onSubmit={(e) => { e.preventDefault(); quickAdd() }}>
        <Input value={quick} onChange={(e) => setQuick(e.target.value)} aria-label={t('shopping.quickAddLabel')} placeholder={t('shopping.quickAdd')} enterKeyHint="done" />
        <Button type="submit" disabled={!quick.trim() || !q.ready}><Plus className="size-4" />{t('common.add')}</Button>
      </form>

      {isLoading ? (
        <p className="text-muted-foreground">{t('common.loading')}</p>
      ) : !view ? null : openCount === 0 && !view.checked.length ? (
        <EmptyState icon={<ShoppingBasket />} title={t('shopping.empty')}>
          <span>{t('shopping.emptyHint')} </span>
          <AppLink to="/planner" className="text-primary hover:underline">{t('nav.planner')}</AppLink>
        </EmptyState>
      ) : (
        <div className="grid gap-4">
          {view.groups.map((g) => (
            <Card key={g.aisle} className="gap-0 py-0">
              <p className="border-b px-3 py-2 text-xs font-semibold tracking-wide text-muted-foreground uppercase">{t(`aisles.${g.aisle}`)} · {g.items.length}</p>
              <ul className="divide-y">
                {g.items.map((item) => (
                  <ItemRow key={item.id} item={item} aisles={view.aisles} onUpdate={(p) => q.update(item.id, p)} onRemove={() => q.remove(item.id)} disabled={!q.ready} />
                ))}
              </ul>
            </Card>
          ))}

          {view.checked.length > 0 && (
            <Card className="gap-0 py-0">
              <div className="flex flex-wrap items-center gap-2 border-b px-3 py-2">
                <p className="text-xs font-semibold tracking-wide text-muted-foreground uppercase">{t('shopping.inCart', { count: view.checked.length })}</p>
                <div className="ms-auto flex gap-1.5">
                  <Button size="xs" variant="outline" onClick={async () => { if (activeId) { await kitchen.clearShopping(activeId); refresh() } }}>
                    <Archive className="size-3.5" />{t('shopping.clearChecked')}
                  </Button>
                </div>
              </div>
              <ul className="divide-y">
                {view.checked.map((item) => (
                  <ItemRow key={item.id} item={item} aisles={view.aisles} onUpdate={(p) => q.update(item.id, p)} onRemove={() => q.remove(item.id)} disabled={!q.ready} />
                ))}
              </ul>
            </Card>
          )}
        </div>
      )}

      {view && view.excluded.length > 0 && (
        <div className="mt-4">
          <Button variant="ghost" size="sm" onClick={() => setShowExcluded((s) => !s)} aria-expanded={showExcluded}>
            <ChevronDown className={cn('size-4 transition-transform', showExcluded && 'rotate-180')} />
            {t('shopping.alreadyHave', { count: view.excluded.length })}
          </Button>
          {showExcluded && (
            <ul className="mt-1 divide-y rounded-lg border opacity-80">
              {view.excluded.map((item) => (
                <ItemRow key={item.id} item={item} aisles={view.aisles} onUpdate={(p) => q.update(item.id, p)} onRemove={() => q.remove(item.id)} disabled={!q.ready} />
              ))}
            </ul>
          )}
        </div>
      )}

      <Dialog open={!!renaming} onOpenChange={(v) => !v && setRenaming(null)}>
        <DialogContent>
          <DialogHeader><DialogTitle>{renaming?.id ? t('shopping.renameList') : t('shopping.newList')}</DialogTitle></DialogHeader>
          <Input autoFocus value={renaming?.name ?? ''} onChange={(e) => setRenaming((r) => (r ? { ...r, name: e.target.value } : r))} />
          <DialogFooter>
            <Button
              disabled={!renaming?.name.trim()}
              onClick={async () => {
                if (!renaming) return
                try {
                  if (renaming.id) await kitchen.renameShoppingList(renaming.id, renaming.name)
                  else selectList((await kitchen.createShoppingList(renaming.name)).id)
                  setRenaming(null)
                  refresh()
                } catch (err) {
                  toast.error(errorText(err))
                }
              }}
            >
              {t('common.save')}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
      {confirmDialog}
    </div>
  )
}
