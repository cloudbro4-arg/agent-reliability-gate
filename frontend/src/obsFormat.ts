import type { MetricMeta, PanelSpec } from './api'

export const LABEL_NAME: Record<string, string> = { route: '경로', status: '상태', method: '메서드', decision: '결정', mode: '모드' }

/** Value with its unit: ratio as %, seconds, requests per second. */
export function fmtValue(n: number | null | undefined, unit: string): string {
  if (n === null || n === undefined || !Number.isFinite(n)) return '—'
  if (unit === 'ratio') return `${(n * 100).toFixed(1)}%`
  if (unit === 's') return n >= 60 ? `${(n / 60).toFixed(1)}분` : `${n.toFixed(3)}s`
  if (unit === 'rps') return `${n.toFixed(2)}/s`
  return `${Number(n.toFixed(4))}`
}

export function newPanel(m: MetricMeta): PanelSpec {
  return { title: m.title, metric: m.id, group_by: m.group_by[0] ?? null, filters: {}, window: m.windowed ? '1h' : null }
}
