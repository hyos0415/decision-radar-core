import { useCallback, useEffect, useRef, useState } from 'react'
import { api, setBaseUrl } from '@renderer/lib/api'
import type { UsageInfo } from '@renderer/lib/api'
import type { BackendStatus } from '../../../shared'

const POLL_MS = 60_000 // 캐시를 읽을 뿐이라 값싸다 — 실제 읽기는 백엔드가 30분마다 · 작업이 끝난 뒤에 한다
const TICK_MS = 30_000 // 「3분 전」이 흐르게
const REFRESH_POLL_MS = 3000
const REFRESH_MAX_MS = 60_000

export interface UsageState {
  usage: UsageInfo | null
  failed: boolean
  refreshing: boolean
  /** 마지막으로 읽은 지 몇 초 (서버가 잰 값 + 받은 뒤 흐른 시간). 값이 없으면 null */
  ageSeconds: number | null
  refresh: () => void
}

// 백엔드가 준비된 뒤부터 사용량 캐시를 60초마다 읽는다 (HYO-279와 같은 방식 — 사이드바는 백엔드보다 먼저 뜬다)
export function useUsage(): UsageState {
  const [usage, setUsage] = useState<UsageInfo | null>(null)
  const [failed, setFailed] = useState(false)
  const [waiting, setWaiting] = useState(false)
  const [receivedAt, setReceivedAt] = useState(0)
  const [now, setNow] = useState(0)
  const ready = useRef(false)
  const alive = useRef(true)
  const waitTimer = useRef<number | null>(null)

  const load = useCallback(() => {
    if (!ready.current) return Promise.resolve(null)
    return api
      .usage()
      .then((u) => {
        if (!alive.current) return null
        setReceivedAt(Date.now())
        setNow(Date.now())
        setUsage(u)
        setFailed(false)
        return u
      })
      .catch(() => {
        if (alive.current) setFailed(true)
        return null
      })
  }, [])

  useEffect(() => {
    alive.current = true
    const onBackend = (b: BackendStatus): void => {
      if (!(b.status === 'ready' && b.baseUrl)) {
        ready.current = false
        return
      }
      setBaseUrl(b.baseUrl)
      ready.current = true
      void load()
    }
    void window.radar.getBackend().then(onBackend)
    const off = window.radar.onBackendStatus(onBackend)
    const poll = window.setInterval(() => void load(), POLL_MS)
    const tick = window.setInterval(() => setNow(Date.now()), TICK_MS)
    return () => {
      alive.current = false
      off()
      window.clearInterval(poll)
      window.clearInterval(tick)
      if (waitTimer.current !== null) window.clearTimeout(waitTimer.current)
    }
  }, [load])

  const refresh = useCallback(() => {
    if (!ready.current) return
    setWaiting(true)
    const started = Date.now()
    const step = (): void => {
      void load().then((u) => {
        if (!alive.current) return
        if ((u && !u.refreshing) || Date.now() - started > REFRESH_MAX_MS) setWaiting(false)
        else waitTimer.current = window.setTimeout(step, REFRESH_POLL_MS)
      })
    }
    api
      .usageRefresh()
      .then(() => {
        waitTimer.current = window.setTimeout(step, 600)
      })
      .catch(() => {
        if (alive.current) setWaiting(false)
      })
  }, [load])

  const ageSeconds =
    usage && usage.stale_seconds !== null
      ? usage.stale_seconds + Math.max(0, Math.round((now - receivedAt) / 1000))
      : null
  return {
    usage,
    failed,
    refreshing: waiting || (usage?.refreshing ?? false),
    ageSeconds,
    refresh
  }
}
