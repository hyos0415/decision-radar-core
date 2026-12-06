import { Loader2, RefreshCw } from 'lucide-react'
import type { UsageWindow } from '@renderer/lib/api'
import type { UsageState } from '@renderer/lib/useUsage'
import { Button } from '@renderer/components/ui/button'
import { COPY } from '../../../copy'

function ageText(seconds: number | null): string | null {
  const c = COPY.usage
  if (seconds === null) return null
  const m = Math.floor(seconds / 60)
  if (m < 1) return c.justNow
  if (m < 60) return c.minutesAgo(m)
  const h = Math.floor(m / 60)
  if (h < 24) return c.hoursAgo(h)
  return c.daysAgo(Math.floor(h / 24))
}

// 2026.12.06 21:20 — 화면 날짜는 YYYY.mm.dd (codex가 준 ISO를 이 기기 시각으로)
function resetText(w: UsageWindow | null | undefined): string | null {
  if (!w) return null
  if (w.resets_text) return w.resets_text
  if (!w.resets_at) return null
  const d = new Date(w.resets_at)
  if (Number.isNaN(d.getTime())) return null
  const p = (n: number): string => String(n).padStart(2, '0')
  return `${d.getFullYear()}.${p(d.getMonth() + 1)}.${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`
}

// 「실행 엔진」 버튼 바로 아래 항상 보이는 한 줄. 스텁(엔진 없음)에서는 아무것도 안 보인다
export function UsageLine({ state }: { state: UsageState }): React.JSX.Element | null {
  const c = COPY.usage
  const { usage } = state
  if (!usage || usage.engine === null) return null
  if (usage.engine === 'api')
    return <div className="engine-usage muted">{usage.note ?? c.apiNote}</div>
  const five = usage.five_hour?.used_percent ?? null
  const week = usage.weekly?.used_percent ?? null
  if (five === null && week === null) {
    return (
      <div className="engine-usage muted">
        {state.refreshing && !usage.error ? c.reading : c.failed}
      </div>
    )
  }
  const resets = [
    resetText(usage.five_hour) && c.resets(c.fiveHour, resetText(usage.five_hour) ?? ''),
    resetText(usage.weekly) && c.resets(c.weekly, resetText(usage.weekly) ?? '')
  ].filter(Boolean)
  const stale = usage.stale
  return (
    <div
      className={stale ? 'engine-usage muted stale' : 'engine-usage'}
      title={[...resets, stale ? c.staleMark : null].filter(Boolean).join('\n')}
    >
      {c.line(five, week, ageText(state.ageSeconds))}
      {stale ? ` (${c.staleMark})` : ''}
    </div>
  )
}

function Row({
  label,
  w
}: {
  label: string
  w: UsageWindow | null | undefined
}): React.JSX.Element | null {
  if (!w) return null
  const pct = Math.max(0, Math.min(100, w.used_percent))
  const reset = resetText(w)
  return (
    <div className="usage-row">
      <div className="engine-row">
        <span>{label}</span>
        <span className="mono">{Math.round(w.used_percent)}%</span>
      </div>
      <div className="usage-bar" aria-hidden="true">
        <div style={{ width: `${pct}%` }} />
      </div>
      {reset && <p className="engine-note">{COPY.usage.resets(label, reset)}</p>}
    </div>
  )
}

// 패널 안 자세히 — 두 창 · 리셋 · 읽은 곳 · 새로고침
export function UsageDetail({ state }: { state: UsageState }): React.JSX.Element | null {
  const c = COPY.usage
  const { usage } = state
  if (!usage || !usage.supported) return null
  return (
    <div className="usage-detail">
      <div className="engine-row">
        <strong>{c.panelTitle}</strong>
        <Button
          size="sm"
          variant="outline"
          disabled={state.refreshing}
          onClick={() => state.refresh()}
        >
          {state.refreshing ? <Loader2 className="spin" size={12} /> : <RefreshCw size={12} />}
          {state.refreshing ? c.refreshing : c.refresh}
        </Button>
      </div>
      <Row label={c.fiveHour} w={usage.five_hour} />
      <Row label={c.weekly} w={usage.weekly} />
      {usage.source && (
        <p className="engine-note">
          {c.sourceLabel}: {c.source[usage.source] ?? usage.source}
          {usage.plan ? ` · ${c.plan} ${usage.plan}` : ''}
          {ageText(state.ageSeconds) ? ` · ${ageText(state.ageSeconds)}` : ''}
        </p>
      )}
      {usage.error && (
        <p className="engine-note tone-warning">
          {c.errorPrefix}: {usage.error}
        </p>
      )}
    </div>
  )
}
