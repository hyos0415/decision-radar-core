import { useState } from 'react'
import { ChevronRight } from 'lucide-react'
import type { Job, RunResult, Schedule } from '@renderer/lib/api'
import { dayLabel, resultLabel, timeOnly } from '@renderer/lib/format'
import { cn } from '@renderer/lib/utils'
import type { StatusKey } from '@renderer/lib/status'
import { PageHeader, StatusIcon } from './Status'
import { COPY } from '../../../copy'

// claude-sonnet-5-5 → Sonnet 5.5 · codex/default → 기본 모델 · codex/<m> → <m>
function modelLabel(model: string): string {
  return model
    .split(',')
    .map((raw) => {
      const m = raw.trim()
      if (m.startsWith('codex/')) return m === 'codex/default' ? COPY.runs.codexDefault : m.slice(6)
      const c = /^claude-([a-z]+)-(\d+)-(\d+)/.exec(m)
      return c ? `${c[1][0].toUpperCase()}${c[1].slice(1)} ${c[2]}.${c[3]}` : m
    })
    .join(', ')
}

// "Codex · 기본 모델 · 세션 2" (HYO-280). Stub runs and records from before the engine field: none.
function engineLabel(r: RunResult): string | null {
  if (!r.engine) return null
  const parts = [COPY.runs.engine[r.engine]]
  const u = r.usage
  if (u?.model) parts.push(modelLabel(u.model))
  if (u && u.model_calls > 0)
    parts.push(
      r.engine === 'api' ? COPY.runs.calls(u.model_calls) : COPY.runs.sessions(u.model_calls)
    )
  return parts.join(' · ')
}

// tags only where they tell something: scheduled · retry runs, runs that did not use their slot,
// demo-mode runs (stub is the default), and the engine the run used
function runTags(r: RunResult): string[] {
  const tags: string[] = []
  if (r.trigger === 'schedule') tags.push(COPY.term.scheduled)
  if (r.trigger === 'retry') tags.push(COPY.runs.retry)
  if (r.hold) tags.push(COPY.runs.hold[r.hold])
  if (r.mode === 'demo') tags.push(COPY.term.demo)
  const e = engineLabel(r)
  if (e) tags.push(e)
  return tags
}

// the expanded detail only carries what the row cannot: drafts and revisit alerts
function hasDetail(r: RunResult): boolean {
  return r.drafts.length > 0 || r.alerts.length > 0
}

function runSummary(r: RunResult): string {
  // a held run's last summary line says why and what to do (log in · run by hand) — clearer than the error code
  if (!r.ok) return (r.hold && r.summary[r.summary.length - 1]) || r.error || COPY.runs.failed
  return r.summary.join(' · ') || '—'
}

function RunRow({
  status,
  time,
  flow,
  tags,
  summary,
  open,
  onToggle
}: {
  status: StatusKey
  time: string
  flow: string
  tags: string[]
  summary: string
  open?: boolean
  onToggle?: () => void
}): React.JSX.Element {
  const content = (
    <>
      <StatusIcon status={status} />
      <span className="mono run-history-time">{time}</span>
      <span className="mono run-history-flow">{flow}</span>
      <span className="run-history-tags">
        {tags.map((t) => (
          <span key={t} className="tag">
            {t}
          </span>
        ))}
      </span>
      <span className="run-history-summary" title={summary}>
        {summary}
      </span>
      {onToggle ? <ChevronRight className="feed-chevron" size={14} /> : <span />}
    </>
  )
  return onToggle ? (
    <button
      className={cn('run-history-row', open && 'open')}
      onClick={onToggle}
      aria-expanded={open}
    >
      {content}
    </button>
  ) : (
    <div className="run-history-row" style={{ cursor: 'default' }}>
      {content}
    </div>
  )
}

function RunDetail({
  r,
  onOpenDecision
}: {
  r: RunResult
  onOpenDecision: (id: string) => void
}): React.JSX.Element {
  return (
    <div className="run-detail">
      {r.drafts.length > 0 && (
        <section>
          <h3>{COPY.runs.drafts}</h3>
          <ul>
            {r.drafts.map((d) => (
              <li key={d.adr}>
                <button className="link-button" onClick={() => onOpenDecision(d.adr)}>
                  <span className="mono text-xs">{d.adr}</span> {d.title}
                </button>
              </li>
            ))}
          </ul>
        </section>
      )}
      {r.alerts.length > 0 && (
        <section>
          <h3>{COPY.runs.alerts}</h3>
          <ul>
            {r.alerts.map((a, i) => (
              <li key={i}>
                <button className="link-button mono text-xs" onClick={() => onOpenDecision(a.adr)}>
                  {a.adr}
                </button>
                <span className="mono text-xs text-muted-foreground">{a.condition}</span>
                <span className="font-semibold">{resultLabel(a.result)}</span>
                {a.message && <span className="truncate text-muted-foreground">{a.message}</span>}
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  )
}

export function RunsView({
  runs,
  error,
  schedule,
  active,
  onOpenDecision
}: {
  runs: RunResult[] | null // newest first
  error: string | null
  schedule: Schedule | null
  active: Job[] // detect · revisit jobs queued or running
  onOpenDecision: (id: string) => void
}): React.JSX.Element {
  const [openId, setOpenId] = useState<string | null>(null)

  const groups: { label: string; items: RunResult[] }[] = []
  for (const r of runs ?? []) {
    const label = dayLabel(r.at)
    const last = groups[groups.length - 1]
    if (last && last.label === label) last.items.push(r)
    else groups.push({ label, items: [r] })
  }

  return (
    <div className="page">
      <PageHeader title={COPY.term.runs} />
      <div className="feed">
        {schedule?.enabled && schedule.flows.length > 0 && (
          <section className="feed-group">
            <h2>{COPY.runs.upcoming}</h2>
            {schedule.flows.map((f) => (
              <RunRow
                key={f.flow}
                status="not_met"
                time={timeOnly(f.next_slot, true)}
                flow={f.flow}
                tags={[COPY.term.scheduled]}
                summary=""
              />
            ))}
          </section>
        )}
        {active.length > 0 && (
          <section className="feed-group">
            <h2>{COPY.runs.running}</h2>
            {active.map((j) => (
              <RunRow
                key={j.id}
                status="running"
                time={timeOnly(j.started ?? j.created)}
                flow={j.kind}
                tags={j.mode === 'demo' ? [COPY.term.demo] : []}
                summary={j.message ?? ''}
              />
            ))}
          </section>
        )}
        {error && <div className="empty-state">{error}</div>}
        {!runs && !error && <div className="empty-state">{COPY.term.loading}</div>}
        {runs && runs.length === 0 && <div className="empty-state">{COPY.runs.empty}</div>}
        {groups.map((g) => (
          <section key={g.label} className="feed-group">
            <h2>{g.label}</h2>
            {g.items.map((r) => (
              <div key={r.id}>
                <RunRow
                  status={r.ok ? 'done' : 'failed'}
                  time={timeOnly(r.at)}
                  flow={r.flow}
                  tags={runTags(r)}
                  summary={runSummary(r)}
                  open={openId === r.id}
                  onToggle={
                    hasDetail(r) ? () => setOpenId(openId === r.id ? null : r.id) : undefined
                  }
                />
                {openId === r.id && hasDetail(r) && (
                  <RunDetail r={r} onOpenDecision={onOpenDecision} />
                )}
              </div>
            ))}
          </section>
        ))}
      </div>
    </div>
  )
}
