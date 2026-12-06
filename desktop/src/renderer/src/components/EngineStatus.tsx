import { useEffect, useRef, useState } from 'react'
import { CheckCircle2, Cpu, Loader2, XCircle } from 'lucide-react'
import { api, setBaseUrl } from '@renderer/lib/api'
import type { EngineInfo, LoginResult } from '@renderer/lib/api'
import type { BackendStatus } from '../../../shared'
import { cn } from '@renderer/lib/utils'
import { Button } from '@renderer/components/ui/button'
import { COPY } from '../../../copy'
import { useUsage } from '@renderer/lib/useUsage'
import { UsageDetail, UsageLine } from './UsageStatus'

const POLL_MS = 3000
const POLL_MAX_MS = 5 * 60 * 1000 // 5분 안에 연결 안 되면 멈추고 「다시 시도」

type Phase = 'idle' | 'polling' | 'timeout'

function summary(info: EngineInfo): { ok: boolean; text: string } {
  const c = COPY.engine
  if (info.engine === null) return { ok: true, text: c.stubNote }
  if (info.engine === 'api')
    return { ok: info.ready, text: info.ready ? c.apiReady : c.disconnected(info.reason) }
  if (info.ready)
    return { ok: true, text: c.connected(info.cli.subscription_type ?? null, info.engine) }
  return { ok: false, text: c.disconnected(info.reason) }
}

// 사이드바 아래 한 줄 + 누르면 열리는 패널. 로그인은 사람이 터미널에서 마친다 — 앱은 코드·토큰을 묻지도 받지도 않는다 (HYO-114)
export function EngineStatus(): React.JSX.Element {
  const [info, setInfo] = useState<EngineInfo | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [open, setOpen] = useState(false)
  const [phase, setPhase] = useState<Phase>('idle')
  const [login, setLogin] = useState<LoginResult | null>(null)
  const [copied, setCopied] = useState(false)
  const card = useRef<HTMLDivElement>(null)
  const timer = useRef<number | null>(null)
  const alive = useRef(true)
  const usage = useUsage() // 구독 사용량 (HYO-271) — 버튼 아래 한 줄 · 패널 자세히

  function stopPolling(): void {
    if (timer.current !== null) window.clearInterval(timer.current)
    timer.current = null
  }

  useEffect(() => {
    alive.current = true
    // 사이드바는 백엔드보다 먼저 뜬다 — 마운트 때 한 번만 물으면 준비 전 실패(「백엔드에 연결하지 못했어요」)가 그대로 남는다 (HYO-279).
    // 백엔드 상태를 지켜보다가 준비되면(재시작 뒤 다시 준비돼도) 그때 묻는다. App이 render 중에 주소를 맞추기 전일 수 있어 여기서도 맞춘다
    const load = (b: BackendStatus): void => {
      if (!(b.status === 'ready' && b.baseUrl)) return
      setBaseUrl(b.baseUrl)
      api
        .engine()
        .then((i) => {
          if (!alive.current) return
          setInfo(i)
          setError(null)
        })
        .catch((e: unknown) => {
          if (alive.current) setError(e instanceof Error ? e.message : COPY.engine.loadFailed)
        })
    }
    void window.radar.getBackend().then(load)
    const off = window.radar.onBackendStatus(load)
    return () => {
      alive.current = false
      off()
      stopPolling()
    }
  }, [])

  useEffect(() => {
    if (!open) return
    const onPointer = (e: PointerEvent): void => {
      if (e.target instanceof Node && !card.current?.contains(e.target)) setOpen(false)
    }
    const onKey = (e: KeyboardEvent): void => {
      if (e.key === 'Escape') setOpen(false)
    }
    window.addEventListener('pointerdown', onPointer)
    window.addEventListener('keydown', onKey)
    return () => {
      window.removeEventListener('pointerdown', onPointer)
      window.removeEventListener('keydown', onKey)
    }
  }, [open])

  function startPolling(): void {
    stopPolling()
    setPhase('polling')
    const started = Date.now()
    timer.current = window.setInterval(() => {
      const expired = (): boolean => Date.now() - started >= POLL_MAX_MS
      api
        .engine(true)
        .then((i) => {
          if (!alive.current) return
          setInfo(i)
          if (i.ready) {
            stopPolling()
            setPhase('idle')
            setLogin(null)
          } else if (expired()) {
            stopPolling()
            setPhase('timeout')
          }
        })
        .catch(() => {
          // 한 번 못 읽은 건 넘긴다 — 시간이 다 되면 멈춘다
          if (alive.current && expired()) {
            stopPolling()
            setPhase('timeout')
          }
        })
    }, POLL_MS)
  }

  async function connect(): Promise<void> {
    setError(null)
    setLogin(null)
    try {
      const r = await api.engineLogin()
      setLogin(r)
      startPolling()
    } catch (e) {
      setPhase('idle')
      setError(e instanceof Error ? e.message : COPY.engine.loadFailed)
    }
  }

  async function copyCommand(command: string): Promise<void> {
    try {
      await navigator.clipboard.writeText(command)
      setCopied(true)
      window.setTimeout(() => setCopied(false), 1500)
    } catch {
      // 복사 못 해도 명령은 화면에 보인다
    }
  }

  const c = COPY.engine
  const s = info ? summary(info) : null
  const codex = info?.engine === 'codex-cli'
  const subscription = info?.engine === 'claude-cli' || codex
  const installed = info?.cli.installed ?? true
  const polling = phase === 'polling'

  return (
    <div className="sidebar-action-card" ref={card}>
      <button
        className={cn('sidebar-action', open && 'active')}
        onClick={() => setOpen((o) => !o)}
        aria-haspopup="dialog"
        aria-expanded={open}
      >
        <Cpu size={15} />
        <span>{c.title}</span>
        <span className="run-row-status">
          {polling ? (
            <Loader2 className="spin" size={12} />
          ) : s ? (
            s.ok ? (
              <CheckCircle2 className="tone-success" size={13} />
            ) : (
              <XCircle className="tone-warning" size={13} />
            )
          ) : null}
        </span>
      </button>
      <UsageLine state={usage} />
      {open && (
        <div className="run-menu engine-panel" role="dialog" aria-label={c.title}>
          <div className="engine-row">
            <strong>{c.title}</strong>
            <span className="mono">{info ? c.name[info.engine ?? 'stub'] : '…'}</span>
          </div>
          {s && (
            <p className={cn('engine-line', s.ok ? 'tone-success' : 'tone-warning')}>{s.text}</p>
          )}
          {info && subscription && info.cli.version && (
            <p className="engine-note mono">{info.cli.version}</p>
          )}
          {info &&
            subscription &&
            info.cli.logged_in &&
            info.cli.auth_method !== (codex ? 'chatgpt' : 'claude.ai') && (
              <p className="engine-note">{codex ? c.notSubscriptionCodex : c.notSubscription}</p>
            )}
          <UsageDetail state={usage} />
          {error && <p className="engine-note tone-danger">{error}</p>}
          {!info && !error && <p className="engine-note">{c.checking}</p>}

          {info && subscription && !info.ready && !installed && (
            <>
              <p className="engine-note">{codex ? c.notInstalledCodex : c.notInstalled}</p>
              <a
                className="engine-link"
                href={codex ? c.installUrlCodex : c.installUrl}
                target="_blank"
                rel="noreferrer"
              >
                {c.installGuide}
              </a>
            </>
          )}

          {info && subscription && !info.ready && installed && (
            <>
              <Button size="sm" disabled={polling} onClick={() => void connect()}>
                {polling && <Loader2 className="spin" size={12} />}
                {phase === 'timeout'
                  ? c.retry
                  : polling
                    ? c.checking
                    : codex
                      ? c.connectCodex
                      : c.connect}
              </Button>
              {login && login.opened && polling && <p className="engine-note">{c.guide}</p>}
              {login && !login.opened && (
                <>
                  <p className="engine-note">{c.noTerminal}</p>
                  <div className="engine-command">
                    <code className="mono">{login.command}</code>
                    <Button
                      size="sm"
                      variant="outline"
                      onClick={() => void copyCommand(login.command)}
                    >
                      {copied ? c.copied : c.copy}
                    </Button>
                  </div>
                  {polling && <p className="engine-note">{c.guide}</p>}
                </>
              )}
              {phase === 'timeout' && <p className="engine-note tone-warning">{c.timeout}</p>}
            </>
          )}
        </div>
      )}
    </div>
  )
}
