import type { PanelSeries } from './api'
import { fmtValue } from './obsFormat'

// 의존성 없는 최소 SVG 라인차트. 여러 시리즈를 겹쳐 그리고 범례를 단다.
// 유효한 숫자 포인트만 사용한다(Prometheus 가 빈 구간에 NaN/null 을 주면 좌표가 NaN 이 되어 path 가 깨지므로 방어).
export function Sparklines({ series, unit }: { series: PanelSeries[]; unit: string }) {
  const W = 260, H = 70, PAD = 4
  // 각 시리즈를 유효 숫자 포인트만 남긴 형태로 정규화
  const clean = series
    .map((s) => ({ label: s.label, points: s.points.filter(([t, v]) => Number.isFinite(Number(t)) && Number.isFinite(Number(v))) as [number, number][] }))
    .filter((s) => s.points.length > 0)
  const all = clean.flatMap((s) => s.points.map(([, v]) => v))
  if (all.length === 0) return <p className="muted">데이터 없음</p>
  const max = Math.max(...all, unit === 'ratio' ? 1 : 0), min = Math.min(...all, 0)
  const span = max - min || 1
  // 덱 팔레트 기반 계열색(청록·골드·빨강·초록·블루그레이). 어두운 면(#1b2943) 위에서 모두 대비 5:1 이상.
  const colors = ['#4bacc6', '#e8a200', '#e57a76', '#3dbb82', '#93a6c2']
  const line = (pts: [number, number][]) => {
    const xs = pts.map(([t]) => t), tmin = Math.min(...xs), tmax = Math.max(...xs), trange = tmax - tmin || 1
    const coord = (t: number, v: number) => {
      const x = PAD + ((t - tmin) / trange) * (W - 2 * PAD)
      const y = H - PAD - ((v - min) / span) * (H - 2 * PAD)
      return [x, y] as const
    }
    if (pts.length === 1) {
      // 점 하나면 선을 못 그리니 가로 기준선을 그린다(NaN 방지 + 시각적 의미)
      const [, y] = coord(pts[0][0], pts[0][1])
      return `M${PAD},${y.toFixed(1)} L${(W - PAD).toFixed(1)},${y.toFixed(1)}`
    }
    return pts.map(([t, v], i) => {
      const [x, y] = coord(t, v)
      return `${i === 0 ? 'M' : 'L'}${x.toFixed(1)},${y.toFixed(1)}`
    }).join(' ')
  }
  const fmt = (n: number) => fmtValue(n, unit)
  return (
    <>
      <svg viewBox={`0 0 ${W} ${H}`} width="100%" height={H} role="img" aria-label={`최근 추이, 최대 ${fmt(max)}`} preserveAspectRatio="none">
        {clean.map((s, i) => (
          <path key={s.label} d={line(s.points)} fill="none" stroke={colors[i % colors.length]} strokeWidth="1.5" vectorEffect="non-scaling-stroke" />
        ))}
      </svg>
      <div className="panel-max">최대 {fmt(max)}</div>
      <div className="panel-legend">
        {clean.slice(0, 6).map((s, i) => (
          <span key={s.label} className="lg" title={s.label}>
            <span className="dot-sw" style={{ background: colors[i % colors.length] }} aria-hidden="true" />
            <span className="lbl">{s.label}</span>
          </span>
        ))}
      </div>
    </>
  )
}
