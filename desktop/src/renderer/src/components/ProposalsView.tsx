import { useCallback, useEffect, useMemo, useState } from 'react'
import { ArrowUpRight, FlaskConical } from 'lucide-react'
import {
  api,
  type Proposal,
  type ProposalList,
  type StatusChange,
  type StatusPrResult
} from '@renderer/lib/api'
import { cn } from '@renderer/lib/utils'
import { dateOnly } from '@renderer/lib/format'
import { Status } from './Status'
import { Button } from './ui/button'
import { Input } from './ui/input'
import { COPY } from '../../../copy'

const P = COPY.decisions.proposals
const CHOICES = ['adopted', 'rejected', 'hold', 'superseded'] as const
type Choice = (typeof CHOICES)[number]

// 사람이 고르는 칸 — 상태 · 이유 · (대체됨이면) 대체한 결정. 추천은 처음 값으로만 채우고 고르는 건 사람이다 (R8)
type Pick = { on: boolean; status: Choice | ''; reason: string; replacedBy: string }
const EMPTY: Pick = { on: false, status: '', reason: '', replacedBy: '' }

const SELECT =
  'h-8 min-w-0 rounded-md border bg-background px-2 text-[13px] outline-none focus-visible:border-ring focus-visible:ring-2 focus-visible:ring-ring/30 disabled:opacity-50'

function complete(p: Pick): boolean {
  return !!p.status && !!p.reason.trim() && (p.status !== 'superseded' || !!p.replacedBy)
}

function Row({
  p,
  pick,
  replacements,
  busy,
  onChange,
  onOpen
}: {
  p: Proposal
  pick: Pick
  replacements: ProposalList['replacements']
  busy: boolean
  onChange: (next: Pick) => void
  onOpen: () => void
}): React.JSX.Element {
  const rec = p.recommendation
  const last = p.last_experiment
  const toggle = (on: boolean): void =>
    // 처음 고를 때 추천이 있으면 상태 칸만 미리 채운다 — 이유는 비워 둬서 사람이 쓴다
    onChange({ ...pick, on, status: on && !pick.status && rec ? rec.status : pick.status })
  return (
    <div className={cn('condition', pick.on && 'selected')}>
      <div className="flex flex-wrap items-center gap-2">
        <input
          type="checkbox"
          aria-label={`${P.pick} ${p.id}`}
          checked={pick.on}
          disabled={busy}
          onChange={(e) => toggle(e.target.checked)}
        />
        <span className="mono text-muted-foreground">{p.id}</span>
        <strong className="min-w-0 flex-1 truncate" title={p.title}>
          {p.title}
        </strong>
        <span className="tag">{p.age_days == null ? P.noAge : P.age(p.age_days)}</span>
        <button
          className="icon-button"
          onClick={onOpen}
          aria-label={`${P.open} ${p.id}`}
          title={P.open}
        >
          <ArrowUpRight size={14} />
        </button>
      </div>
      <p className="text-xs text-muted-foreground">
        <span className="mono">{p.technology}</span>
        {p.use && ` · ${p.use}`}
      </p>
      <div className="mt-1 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs">
        <span className="inline-flex items-center gap-1.5">
          <FlaskConical size={13} className="text-muted-foreground" />
          <span className="text-muted-foreground">{P.lastExperiment}</span>
          {last ? (
            <>
              <Status
                status={last.ok ? 'done' : 'undetermined'}
                label={last.verdict_text}
                strong={false}
              />
              {last.stub && <span className="tag mono">{P.stub}</span>}
              <span className="text-muted-foreground">{dateOnly(last.at)}</span>
            </>
          ) : (
            <span className="text-muted-foreground">{P.noExperiment}</span>
          )}
        </span>
        <span>
          <span className="text-muted-foreground">{P.todo} </span>
          {p.todo ?? P.noTodo}
        </span>
      </div>
      <p className="mt-1 text-xs">
        <span className="text-muted-foreground">{P.recommend} </span>
        {rec ? (
          <>
            <strong>{P.statusLabel[rec.status]}</strong>
            <span className="text-muted-foreground"> — {rec.reason}</span>
          </>
        ) : (
          <span className="text-muted-foreground">{P.noRecommend}</span>
        )}
      </p>
      {pick.on && (
        <div className="mt-2 flex flex-wrap items-center gap-2">
          <select
            className={SELECT}
            aria-label={`${p.id} ${P.statusPlaceholder}`}
            value={pick.status}
            disabled={busy}
            onChange={(e) =>
              onChange({
                ...pick,
                status: e.target.value as Choice | '',
                replacedBy: e.target.value === 'superseded' ? pick.replacedBy : ''
              })
            }
          >
            <option value="">{P.statusPlaceholder}</option>
            {CHOICES.map((c) => (
              <option key={c} value={c}>
                {P.statusLabel[c]}
              </option>
            ))}
          </select>
          {pick.status === 'superseded' && (
            <select
              className={cn(SELECT, 'max-w-64')}
              aria-label={`${p.id} ${P.replacedPlaceholder}`}
              value={pick.replacedBy}
              disabled={busy}
              onChange={(e) => onChange({ ...pick, replacedBy: e.target.value })}
            >
              <option value="">{P.replacedPlaceholder}</option>
              {replacements
                .filter((r) => r.id !== p.id)
                .map((r) => (
                  <option key={r.id} value={r.id}>
                    {r.id} {r.title}
                  </option>
                ))}
            </select>
          )}
          <Input
            className="min-w-64 flex-1"
            aria-label={`${p.id} ${P.reasonPlaceholder}`}
            placeholder={P.reasonPlaceholder}
            value={pick.reason}
            disabled={busy}
            onChange={(e) => onChange({ ...pick, reason: e.target.value.replace(/[\r\n]+/g, ' ') })}
          />
        </div>
      )}
    </div>
  )
}

function Result({ r }: { r: StatusPrResult }): React.JSX.Element {
  return (
    <div className="condition" role="status">
      <div>
        <strong>{r.title}</strong>
        {r.stub && <span className="tag mono">{P.stub}</span>}
      </div>
      <p>{r.stub ? P.stubResult : r.message}</p>
      {r.pr_url && r.pr_number != null && (
        <p>
          <a href={r.pr_url} target="_blank" rel="noreferrer" className="hover:underline">
            {P.openPr(r.pr_number)}
          </a>
        </p>
      )}
      {r.changes.map((c) => (
        <p key={c.adr} className="text-xs text-muted-foreground">
          <span className="mono">{c.adr}</span> {P.statusLabel[c.status]}
          {c.replaced_by && ` (${c.replaced_by})`} — {c.reason}
          {c.watch_removed && ` · ${P.watchRemoved}`}
        </p>
      ))}
    </div>
  )
}

// 제안 정리 (HYO-247) — proposed 결정마다 나이 · 지난 실험 · 남은 일 · 추천(표시일 뿐)을 보이고, 사람이 고른 status를 ADR repo PR 하나로 묶는다.
// 앱은 ADR 파일을 고치지 않는다 (R8) — PR까지만. merge가 곧 결정이다
export function ProposalsView({
  onSelect,
  refreshKey
}: {
  onSelect: (id: string) => void
  refreshKey: number
}): React.JSX.Element {
  const [data, setData] = useState<ProposalList | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [picks, setPicks] = useState<Record<string, Pick>>({})
  const [busy, setBusy] = useState(false)
  const [prErr, setPrErr] = useState<string | null>(null)
  const [result, setResult] = useState<StatusPrResult | null>(null)

  const load = useCallback((): void => {
    api
      .proposals()
      .then((r) => {
        setData(r)
        setErr(null)
      })
      .catch((e) => setErr(e instanceof Error ? e.message : String(e)))
  }, [])

  useEffect(load, [load, refreshKey])

  const chosen = useMemo(() => Object.entries(picks).filter(([, p]) => p.on), [picks])
  const ready = chosen.length > 0 && chosen.every(([, p]) => complete(p))

  const make = (): void => {
    const changes: StatusChange[] = chosen.map(([adr, p]) => ({
      adr,
      status: p.status as Choice,
      reason: p.reason.trim(),
      replaced_by: p.status === 'superseded' ? p.replacedBy : null
    }))
    setBusy(true)
    setPrErr(null)
    setResult(null)
    api
      .statusPr(changes)
      .then((r) => {
        setResult(r)
        // 스텁은 아무것도 안 바뀌었으니 고른 채로 둔다 — 실사용은 PR이 열렸으니 비운다 (merge 전까지 제안으로 남는다)
        if (!r.stub) setPicks({})
        load()
      })
      .catch((e) => setPrErr(P.failed(e instanceof Error ? e.message : String(e))))
      .finally(() => setBusy(false))
  }

  if (err && !data) return <div className="empty-state">{P.loadFailed(err)}</div>
  if (!data) return <div className="empty-state">{COPY.term.loading}</div>

  return (
    <div className="decision-table-scroll">
      <div className="px-4 py-3">
        <p className="text-xs text-muted-foreground">{P.intro}</p>
        {data.items.length === 0 && <div className="empty-state">{P.empty}</div>}
        {data.items.map((p) => (
          <Row
            key={p.id}
            p={p}
            pick={picks[p.id] ?? EMPTY}
            replacements={data.replacements}
            busy={busy}
            onChange={(next) => setPicks((s) => ({ ...s, [p.id]: next }))}
            onOpen={() => onSelect(p.id)}
          />
        ))}
        {data.items.length > 0 && (
          <div className="mt-3 flex flex-wrap items-center gap-3">
            <Button size="sm" disabled={!ready || busy} onClick={make}>
              {busy ? P.making : P.make}
            </Button>
            <span className="text-xs text-muted-foreground">
              {chosen.length === 0
                ? P.none
                : ready
                  ? P.selected(chosen.length)
                  : `${P.selected(chosen.length)} — ${P.missing}`}
            </span>
          </div>
        )}
        {data.items.length > 0 && <p className="mt-1 text-xs text-muted-foreground">{P.note}</p>}
        {prErr && <p className="tone-warning mt-2 text-xs">{prErr}</p>}
        {result && <Result r={result} />}
      </div>
    </div>
  )
}
