import { cn } from '@renderer/lib/utils'
import { COPY } from '../../../copy'

// repo 보기 (HYO-302) — 「전체」 + 대상 repo마다 한 칸. repo가 둘 미만이면 고를 게 없어 그리지 않는다
export function RepoFilter({
  repos,
  value,
  onChange
}: {
  repos: string[]
  value: string | null
  onChange: (v: string | null) => void
}): React.JSX.Element | null {
  if (repos.length < 2) return null
  return (
    <div className="segmented" role="group" aria-label={COPY.repo.label}>
      <button className={cn(value === null && 'active')} onClick={() => onChange(null)}>
        {COPY.repo.all}
      </button>
      {repos.map((r) => (
        <button key={r} className={cn(value === r && 'active')} onClick={() => onChange(r)}>
          {r}
        </button>
      ))}
    </div>
  )
}
