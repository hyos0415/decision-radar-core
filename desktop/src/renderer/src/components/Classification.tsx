import type { DecisionDetail } from '@renderer/lib/api'
import { COPY } from '../../../copy'

const C = COPY.classification

export function Classification({
  value
}: {
  value: DecisionDetail['classification']
}): React.JSX.Element | null {
  if (!value) return null
  return (
    <section className="panel-section">
      <h3>{C.title}</h3>
      {!value.known ? (
        <p className="text-xs text-muted-foreground">{C.unknown}</p>
      ) : (
        <>
          <p className="text-xs text-muted-foreground">{C.parents}</p>
          {value.path.length ? (
            <ul className="text-xs">
              {value.path.map((p) => (
                <li key={p.id}>
                  <span className="tag mono">{p.label}</span>
                  {value.path.length === 1 && (
                    <>
                      {' › '}
                      <span className="tag mono">{value.label}</span>
                    </>
                  )}
                  {' · '}
                  {C.relation[p.relation]}
                </li>
              ))}
            </ul>
          ) : (
            <p className="text-xs">{C.root}</p>
          )}
          {value.siblings.length > 0 && (
            <>
              <p className="text-xs text-muted-foreground">{C.siblings}</p>
              <div className="detail-meta">
                {value.siblings.map((s) => (
                  <span className="tag mono" key={s.id}>
                    {s.label} · {C.relation[s.relation]}
                  </span>
                ))}
                {value.siblings_more > 0 && <span>{C.more(value.siblings_more)}</span>}
              </div>
            </>
          )}
          {value.slots.length > 0 && (
            <>
              <p className="text-xs text-muted-foreground">{C.slots}</p>
              {value.slots.map((s) => (
                <div key={s.id}>
                  <span className="tag mono">{s.name}</span>
                  {s.alternatives.length > 0 && (
                    <>
                      <p className="text-xs text-muted-foreground">{C.alternatives}</p>
                      <div className="detail-meta">
                        {s.alternatives.map((a) => (
                          <span className="tag mono" key={a}>
                            {a}
                          </span>
                        ))}
                        {s.alternatives_more > 0 && <span>{C.more(s.alternatives_more)}</span>}
                      </div>
                    </>
                  )}
                </div>
              ))}
            </>
          )}
        </>
      )}
    </section>
  )
}
