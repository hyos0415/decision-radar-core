import { useMemo, useState } from 'react'
import { Check, ChevronDown } from 'lucide-react'
import { Popover, PopoverContent, PopoverTrigger } from '@renderer/components/ui/popover'
import { Button } from '@renderer/components/ui/button'
import { cn } from '@renderer/lib/utils'
import { COPY } from '../../../copy'

// repo 보기 (HYO-303) — 검색 · 다중 선택 · 건수가 있는 드롭다운. repo가 둘 미만이면 고를 게 없어 그리지 않는다
export function RepoPicker({
  repos,
  value,
  counts,
  onChange
}: {
  repos: string[]
  value: string[]
  counts: Record<string, number>
  onChange: (v: string[]) => void
}): React.JSX.Element | null {
  const [open, setOpen] = useState(false)
  const [q, setQ] = useState('')
  const [active, setActive] = useState(0)

  // 행 0은 「전체」, 그다음이 검색에 걸린 repo
  const shown = useMemo(() => {
    const needle = q.trim().toLowerCase()
    return repos.filter((r) => !needle || r.toLowerCase().includes(needle))
  }, [repos, q])
  const rowCount = shown.length + 1

  if (repos.length < 2) return null

  const label =
    value.length === 0
      ? COPY.repo.triggerAll
      : value.length === 1
        ? COPY.repo.triggerOne(value[0])
        : COPY.repo.triggerMany(value[0], value.length - 1)

  const toggleRow = (i: number): void => {
    if (i === 0) {
      onChange([])
      return
    }
    const r = shown[i - 1]
    if (!r) return
    onChange(value.includes(r) ? value.filter((x) => x !== r) : [...value, r])
  }

  const onKeyDown = (e: React.KeyboardEvent): void => {
    if (e.key === 'ArrowDown') {
      e.preventDefault()
      setActive((a) => (a + 1) % rowCount)
    } else if (e.key === 'ArrowUp') {
      e.preventDefault()
      setActive((a) => (a - 1 + rowCount) % rowCount)
    } else if (e.key === 'Enter' || (e.key === ' ' && !q)) {
      // 검색어를 치는 중의 공백은 글자로 둔다
      e.preventDefault()
      toggleRow(active)
    }
  }

  return (
    <Popover
      open={open}
      onOpenChange={(o) => {
        setOpen(o)
        if (o) {
          setQ('')
          setActive(0)
        }
      }}
    >
      <PopoverTrigger asChild>
        <Button variant="outline" size="sm" aria-label={COPY.repo.label}>
          {label}
          <ChevronDown className="size-3.5 text-muted-foreground" />
        </Button>
      </PopoverTrigger>
      <PopoverContent
        onOpenAutoFocus={(e) => {
          // 열리면 검색칸에 바로 커서
          e.preventDefault()
          ;(e.currentTarget as HTMLElement).querySelector('input')?.focus()
        }}
      >
        <input
          className="mb-1 h-7 w-full rounded-md border bg-background px-2 text-xs outline-none focus-visible:ring-2 focus-visible:ring-ring/50"
          placeholder={COPY.repo.search}
          aria-label={COPY.repo.search}
          value={q}
          onChange={(e) => {
            setQ(e.target.value)
            // 검색어가 있고 걸린 repo가 있으면 첫 결과로 — Enter가 「전체」(선택 지우기)가 아니라 찾은 repo를 고르게
            const needle = e.target.value.trim().toLowerCase()
            setActive(needle && repos.some((r) => r.toLowerCase().includes(needle)) ? 1 : 0)
          }}
          onKeyDown={onKeyDown}
        />
        <div role="listbox" aria-multiselectable="true" aria-label={COPY.repo.label}>
          {shown.length === 0 && (
            <div className="px-2 py-1.5 text-xs text-muted-foreground">{COPY.repo.noMatch}</div>
          )}
          <Row
            active={active === 0}
            selected={value.length === 0}
            name={COPY.repo.all}
            onHover={() => setActive(0)}
            onClick={() => toggleRow(0)}
          />
          {shown.map((r, i) => (
            <Row
              key={r}
              active={active === i + 1}
              selected={value.includes(r)}
              name={r}
              count={counts[r] ?? 0}
              onHover={() => setActive(i + 1)}
              onClick={() => toggleRow(i + 1)}
            />
          ))}
        </div>
      </PopoverContent>
    </Popover>
  )
}

function Row({
  active,
  selected,
  name,
  count,
  onHover,
  onClick
}: {
  active: boolean
  selected: boolean
  name: string
  count?: number
  onHover: () => void
  onClick: () => void
}): React.JSX.Element {
  return (
    <div
      role="option"
      aria-selected={selected}
      className={cn(
        'flex cursor-pointer items-center gap-2 rounded-sm px-2 py-1.5 text-xs',
        active && 'bg-accent'
      )}
      onMouseEnter={onHover}
      onClick={onClick}
    >
      <span className="flex size-3.5 shrink-0 items-center justify-center rounded-[3px] border">
        {selected && <Check className="size-3" />}
      </span>
      <span className="min-w-0 flex-1 truncate">{name}</span>
      {count !== undefined && <span className="mono text-muted-foreground">{count}</span>}
    </div>
  )
}
