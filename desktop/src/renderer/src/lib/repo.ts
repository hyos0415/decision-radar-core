// repo 보기 (HYO-302) — 어느 대상 repo의 소식인지 거르는 규칙. 필터가 null이면 전체.
const STORE_KEY = 'radar.repoFilter'

/** affected가 비었으면(어느 repo 것인지 모름) 항상 보인다 */
export function matchesAffected(
  affected: ReadonlyArray<{ repo: string }>,
  filter: string | null
): boolean {
  return filter === null || affected.length === 0 || affected.some((a) => a.repo === filter)
}

/** 목록 묶음의 repos가 비었으면(모름) 항상 보인다 */
export function matchesRepos(
  repos: ReadonlyArray<string> | undefined,
  filter: string | null
): boolean {
  return filter === null || !repos || repos.length === 0 || repos.includes(filter)
}

export function loadRepoFilter(): string | null {
  try {
    return localStorage.getItem(STORE_KEY)
  } catch {
    return null
  }
}

export function saveRepoFilter(v: string | null): void {
  try {
    if (v === null) localStorage.removeItem(STORE_KEY)
    else localStorage.setItem(STORE_KEY, v)
  } catch {
    // 저장소를 못 써도 화면은 그대로 돈다
  }
}
