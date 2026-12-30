import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { api } from './api'
import type { AlertRuleRow, DashboardRow, ObsCatalog } from './api'
import { ObservabilityScreen } from './ObservabilityScreen'
import { fmtValue } from './obsFormat'

const cat: ObsCatalog = {
  configured: true, windows: ['5m', '1h', '24h'], ranges: ['1h', '6h'], default_range: '1h',
  metrics: [
    { id: 'latency_p95', title: '지연 p95', unit: 's', group_by: ['route'], filters: ['route', 'method'], windowed: false, description: '' },
    { id: 'gate_blocked', title: '차단된 결정 수', unit: 'count', group_by: [], filters: [], windowed: true, description: '' },
    { id: 'error_ratio', title: '5xx 에러 비율', unit: 'ratio', group_by: ['route'], filters: ['route'], windowed: false, description: '' },
  ],
}
const builtin: DashboardRow = { id: 'default', name: '기본', builtin: true, updated_by: null, updated_at: null,
  panels: [{ title: 'p95 지연', metric: 'latency_p95', group_by: 'route', filters: {}, window: null }] }
const series = { metric: 'latency_p95', unit: 's', range: '1h', step: 30, series: [{ label: '/v1/runs', points: [[1, '0.2'], [2, '0.4']] as [number, string][] }] }
const firing: AlertRuleRow = { id: 'r1', name: '느린 API', metric: 'latency_p95', group_by: 'route', filters: {}, window: null, op: '>', threshold: 1.5,
  for_minutes: 5, severity: 'critical', no_data: 'ok', enabled: true, state: 'firing', last_value: 2.25, last_labels: ['/v1/runs'],
  last_error: null, last_evaluated_at: null, last_fired_at: '2026-12-30T04:00:00Z' }

beforeEach(() => {
  vi.spyOn(api, 'obsMetrics').mockResolvedValue(cat)
  vi.spyOn(api, 'obsQuery').mockResolvedValue(series)
})
afterEach(() => vi.restoreAllMocks())

describe('관측 대시보드', () => {
  it('기본 대시보드를 그리고, 관리자가 아니면 편집 버튼이 없다', async () => {
    vi.spyOn(api, 'dashboards').mockResolvedValue([builtin])
    render(<ObservabilityScreen admin={false} />)
    expect(await screen.findByRole('heading', { name: 'p95 지연' })).toBeInTheDocument()
    await waitFor(() => expect(screen.getByRole('img', { name: /최근 추이/ })).toBeInTheDocument())
    expect(screen.queryByRole('button', { name: /복사해서/ })).not.toBeInTheDocument()
  })

  it('관리자는 기본을 복사해 패널을 추가·이동·수정하고 저장한다', async () => {
    vi.spyOn(api, 'dashboards').mockResolvedValue([builtin])
    const create = vi.spyOn(api, 'createDashboard').mockResolvedValue({ ...builtin, id: 'd1', builtin: false, name: '운영' })
    render(<ObservabilityScreen admin />)
    await userEvent.click(await screen.findByRole('button', { name: '복사해서 새로 만들기' }))
    const name = screen.getByLabelText('대시보드 이름')
    await userEvent.clear(name); await userEvent.type(name, '운영')
    await userEvent.selectOptions(screen.getByLabelText('추가할 지표'), 'gate_blocked')
    await userEvent.click(screen.getByRole('button', { name: '패널 추가' }))
    await userEvent.selectOptions(screen.getByLabelText('2번 집계 기간'), '24h')
    await userEvent.click(screen.getByRole('button', { name: '2번 패널 위로' }))
    await userEvent.selectOptions(screen.getByLabelText('2번 필터 항목'), 'method')
    await userEvent.type(screen.getByLabelText('2번 필터 값'), 'GET')
    await userEvent.click(screen.getByRole('button', { name: '저장' }))
    await waitFor(() => expect(create).toHaveBeenCalled())
    expect(create.mock.calls[0][0]).toEqual({ name: '운영', panels: [
      { title: '차단된 결정 수', metric: 'gate_blocked', group_by: null, filters: {}, window: '24h' },
      { title: 'p95 지연', metric: 'latency_p95', group_by: 'route', filters: { method: 'GET' }, window: null },
    ] })
  })

  it('저장한 대시보드는 편집·삭제할 수 있고 기본은 지울 수 없다', async () => {
    const mine: DashboardRow = { ...builtin, id: 'd1', name: '운영', builtin: false }
    vi.spyOn(api, 'dashboards').mockResolvedValue([builtin, mine])
    const del = vi.spyOn(api, 'deleteDashboard').mockResolvedValue({ deleted: true })
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    render(<ObservabilityScreen admin />)
    await screen.findByRole('button', { name: '복사해서 새로 만들기' })
    expect(screen.queryByRole('button', { name: '삭제' })).not.toBeInTheDocument()
    await userEvent.selectOptions(screen.getByLabelText('대시보드'), 'd1')
    expect(screen.getByRole('button', { name: '편집' })).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: '삭제' }))
    expect(del).toHaveBeenCalledWith('d1')
  })
})

describe('알림 규칙', () => {
  it('상태·현재 값·이력을 보이고, 관리자는 미리 보기 후 규칙을 만든다', async () => {
    vi.spyOn(api, 'dashboards').mockResolvedValue([builtin])
    vi.spyOn(api, 'alertRules').mockResolvedValue([firing])
    vi.spyOn(api, 'alertEvents').mockResolvedValue([{ kind: 'firing', value: 2.25, labels: ['/v1/runs'], at: '2026-12-30T04:00:00Z' }])
    const preview = vi.spyOn(api, 'previewAlertRule').mockResolvedValue({ met: false, value: 0.01, labels: [] })
    const create = vi.spyOn(api, 'createAlertRule').mockResolvedValue({ ...firing, id: 'r2' })
    render(<ObservabilityScreen admin />)
    await userEvent.click(await screen.findByRole('button', { name: '알림 규칙' }))
    const row = (await screen.findByText(/느린 API/)).closest('tr')!
    expect(within(row).getByText('발생')).toBeInTheDocument()
    expect(within(row).getByText(/2\.250s/)).toBeInTheDocument()
    await userEvent.click(within(row).getByRole('button', { name: '이력' }))
    expect(await screen.findByText(/발생 · 2\.250s · \/v1\/runs/)).toBeInTheDocument()

    await userEvent.type(screen.getByLabelText('규칙 이름'), '에러 많음')
    await userEvent.clear(screen.getByLabelText('기준값')); await userEvent.type(screen.getByLabelText('기준값'), '0.1')
    await userEvent.click(screen.getByRole('button', { name: '지금 값 확인' }))
    expect(await screen.findByText(/지금 값 1\.0% · 조건을 만족하지 않습니다/)).toBeInTheDocument()
    expect(preview.mock.calls[0][0]).toMatchObject({ metric: 'error_ratio', threshold: 0.1 })
    await userEvent.click(screen.getByRole('button', { name: '추가' }))
    await waitFor(() => expect(create).toHaveBeenCalledWith(expect.objectContaining({ name: '에러 많음', op: '>', threshold: 0.1, for_minutes: 5 })))
  })

  it('관리자가 아니면 규칙 추가와 끄기가 없다', async () => {
    vi.spyOn(api, 'dashboards').mockResolvedValue([builtin])
    vi.spyOn(api, 'alertRules').mockResolvedValue([firing])
    render(<ObservabilityScreen admin={false} />)
    await userEvent.click(await screen.findByRole('button', { name: '알림 규칙' }))
    await screen.findByText(/느린 API/)
    expect(screen.queryByRole('form', { name: '규칙 추가' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '끄기' })).not.toBeInTheDocument()
  })
})

describe('fmtValue', () => {
  it('단위별로 보인다', () => {
    expect([fmtValue(0.05, 'ratio'), fmtValue(1.5, 's'), fmtValue(2, 'rps'), fmtValue(3, 'count'), fmtValue(null, 's')]).toEqual(['5.0%', '1.500s', '2.00/s', '3', '—'])
  })
})
