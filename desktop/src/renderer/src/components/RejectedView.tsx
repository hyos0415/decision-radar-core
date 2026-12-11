import { useCallback, useEffect, useState } from 'react'
import { Loader2 } from 'lucide-react'
import { toast } from 'sonner'
import { api, type RejectedDraft } from '@renderer/lib/api'
import { cn } from '@renderer/lib/utils'
import { dateOnly, weekLabel } from '@renderer/lib/format'
import { Button } from './ui/button'
import { Input } from './ui/input'
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogTitle
} from './ui/alert-dialog'
import { PageHeader } from './Status'
import { COPY } from '../../../copy'

const T = COPY.rejected

function errText(e: unknown): string {
  return e instanceof Error ? e.message : String(e)
}

const rowKey = (r: RejectedDraft): string => `${r.item}\n${r.source}`

// 기각 취소 (HYO-314) — 기각한 detect 초안 · 「확인 필요」 후보. 줄마다 [기각 취소 · 다시 초안] → 사유 한 줄 + 확인.
// 기각은 취소해도 기록이 남는다. 다시 초안은 모델을 부른다(실사용은 몇 분) — 도는 동안 모든 버튼을 막는다.
export function RejectedView({
  refreshKey,
  onChanged
}: {
  refreshKey: number
  onChanged: () => void
}): React.JSX.Element {
  const [rows, setRows] = useState<RejectedDraft[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [target, setTarget] = useState<RejectedDraft | null>(null)
  const [why, setWhy] = useState('')
  const [working, setWorking] = useState<string | null>(null)
  const [notes, setNotes] = useState<Record<string, string>>({})

  const load = useCallback((): void => {
    api
      .rejectedDrafts()
      .then((r) => {
        setRows(r.items)
        setError(null)
      })
      .catch((e) => setError(errText(e)))
  }, [])

  useEffect(load, [load, refreshKey])

  function ask(r: RejectedDraft): void {
    setWhy('')
    setTarget(r)
  }

  async function run(r: RejectedDraft, reason: string): Promise<void> {
    setWorking(rowKey(r))
    try {
      const res = await api.redraft(r.item, r.source, reason)
      setNotes((n) => ({ ...n, [rowKey(r)]: res.message ?? '' }))
      if (res.outcome === 'drafted') toast.success(res.message ?? T.drafted)
      else toast.message(res.message ?? T.noDraft)
      onChanged()
    } catch (e) {
      toast.error(T.failed(errText(e)))
    } finally {
      setWorking(null)
      load()
    }
  }

  const busy = working !== null
  return (
    <div className="page">
      <PageHeader title={T.title} count={rows?.length} subtitle={T.intro} />
      {error && <p className="tone-warning text-xs">{error}</p>}
      {rows && rows.length === 0 && <p className="text-xs text-muted-foreground">{T.empty}</p>}
      <ul className="m-0 list-none p-0">
        {(rows ?? []).map((r) => {
          const key = rowKey(r)
          return (
            <li
              key={key}
              className={cn('flex items-start gap-3 border-b py-2.5', r.cancelled && 'opacity-80')}
            >
              <div className="min-w-0 flex-1">
                <div className="flex min-w-0 items-baseline gap-2">
                  <span className="truncate text-[13px] font-medium">{r.title}</span>
                  <span className="tag">{r.via === 'check' ? T.viaCheck : T.viaDraft}</span>
                  {r.week && (
                    <span className="text-xs text-muted-foreground">{weekLabel(r.week)}</span>
                  )}
                </div>
                <p className="mono truncate text-xs text-muted-foreground">{r.source}</p>
                <p className="text-xs text-muted-foreground">
                  {T.rejectedAt(dateOnly(r.rejected_at))}
                  {r.cancelled && ` · ${T.cancelledAt(dateOnly(r.cancelled_at))}`}
                  {r.cancel_why && ` · ${r.cancel_why}`}
                </p>
                {(notes[key] || r.new_item) && (
                  <p className="mt-1 text-xs">{notes[key] || T.hasDraft(r.new_item ?? '')}</p>
                )}
              </div>
              <div className="flex shrink-0 items-center gap-1.5">
                {r.new_item ? null : (
                  <Button
                    size="sm"
                    disabled={busy}
                    onClick={() => (r.cancelled ? void run(r, '') : ask(r))}
                  >
                    {working === key ? (
                      <>
                        <Loader2 className="spin" size={13} /> {T.working}
                      </>
                    ) : r.cancelled ? (
                      T.retry
                    ) : (
                      T.action
                    )}
                  </Button>
                )}
              </div>
            </li>
          )
        })}
      </ul>

      <AlertDialog open={target !== null} onOpenChange={(o) => !o && setTarget(null)}>
        <AlertDialogContent>
          <AlertDialogTitle>{T.confirm.title}</AlertDialogTitle>
          <AlertDialogDescription>{T.confirm.body(target?.title ?? '')}</AlertDialogDescription>
          <Input
            autoFocus
            placeholder={T.confirm.why}
            value={why}
            onChange={(e) => setWhy(e.target.value)}
          />
          <div className="flex justify-end gap-2">
            <AlertDialogCancel>{COPY.term.cancel}</AlertDialogCancel>
            <AlertDialogAction
              disabled={!why.trim()}
              onClick={() => target && void run(target, why.trim())}
            >
              {T.action}
            </AlertDialogAction>
          </div>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  )
}
