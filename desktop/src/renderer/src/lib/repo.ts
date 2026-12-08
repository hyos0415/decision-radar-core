// repo 보기 (HYO-302 · HYO-303) — 어느 대상 repo의 소식인지 거르는 규칙. 필터가 빈 배열이면 전체.
const STORE_KEY = 'radar.repoFilter'

/** affected가 비었으면(어느 repo 것인지 모름) 항상 보인다 */
export function matchesAffected(
  affected: ReadonlyArray<{ repo: string }>,
  filters: ReadonlyArray<string>
): boolean {
  return (
    filters.length === 0 || affected.length === 0 || affected.some((a) => filters.includes(a.repo))
  )
}

/** 목록 묶음의 repos가 비었으면(모름) 항상 보인다 */
export function matchesRepos(
  repos: ReadonlyArray<string> | undefined,
  filters: ReadonlyArray<string>
): boolean {
  return (
    filters.length === 0 || !repos || repos.length === 0 || repos.some((r) => filters.includes(r))
  )
}

/** affected 목록들에서 repo별 건수를 센다 (한 항목에 같은 repo가 둘이어도 1건) */
export function countByAffected(
  lists: ReadonlyArray<ReadonlyArray<{ repo: string }>>
): Record<string, number> {
  const out: Record<string, number> = {}
  for (const affected of lists) {
    for (const r of new Set(affected.map((a) => a.repo))) out[r] = (out[r] ?? 0) + 1
  }
  return out
}

/**
 * 저장값 읽기. HYO-302 때는 문자열 하나를 그대로 저장했다 — JSON이 아닌 값은 [값]으로 옮겨 읽는다
 */
export function loadRepoFilter(): string[] {
  try {
    const raw = localStorage.getItem(STORE_KEY)
    if (!raw) return []
    try {
      const v: unknown = JSON.parse(raw)
      if (Array.isArray(v)) return v.filter((x): x is string => typeof x === 'string')
      if (typeof v === 'string') return [v]
      return []
    } catch {
      return [raw]
    }
  } catch {
    return []
  }
}

export function saveRepoFilter(v: ReadonlyArray<string>): void {
  try {
    if (v.length === 0) localStorage.removeItem(STORE_KEY)
    else localStorage.setItem(STORE_KEY, JSON.stringify(v))
  } catch {
    // 저장소를 못 써도 화면은 그대로 돈다
  }
}
