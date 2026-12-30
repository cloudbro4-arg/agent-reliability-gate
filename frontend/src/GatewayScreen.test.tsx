import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { api } from './api'
import { GatewayScreen } from './GatewayScreen'

afterEach(() => vi.restoreAllMocks())
const status = { enabled: true, public_url: 'https://gw.example.com', reachable: true, models: [{ model: 'm-a', priced: true }],
  max_budget_usd: 5, budget_duration: '30d', spend_usd: 1, budget_reset_at: '2027-01-01T00:00:00Z' }

describe('AI 키·예산', () => {
  it('게이트웨이가 꺼진 설치는 켜는 방법만 보인다', async () => {
    vi.spyOn(api, 'gatewayStatus').mockResolvedValue({ ...status, enabled: false })
    render(<GatewayScreen slug="p1" role="admin" />)
    expect(await screen.findByText(/ENABLE_GATEWAY=1/)).toBeInTheDocument()
  })

  it('응답이 없으면 지출을 0 이 아니라 확인 불가로 보인다', async () => {
    vi.spyOn(api, 'gatewayStatus').mockResolvedValue({ ...status, reachable: false, spend_usd: null })
    vi.spyOn(api, 'gatewayUsage').mockRejectedValue(new Error('x'))
    render(<GatewayScreen slug="p1" role="viewer" />)
    expect((await screen.findAllByText('확인 불가')).length).toBe(2)
    expect(screen.queryByRole('form', { name: '키 발급' })).not.toBeInTheDocument()
  })

  it('발급한 키는 한 번 보여 주고 닫으면 사라진다', async () => {
    vi.spyOn(api, 'gatewayStatus').mockResolvedValue(status)
    vi.spyOn(api, 'gatewayKeys').mockResolvedValue([])
    vi.spyOn(api, 'gatewayUsage').mockResolvedValue({ from: '', to: '', models: [], keys: [] })
    vi.spyOn(api, 'createGatewayKey').mockResolvedValue({ id: '1', alias: 'ci', models: ['m-a'], max_budget_usd: null, budget_duration: null,
      created_by: 'a', created_at: '', revoked_at: null, revoked_by: null, key: 'sk-once' })
    render(<GatewayScreen slug="p1" role="admin" />)
    await userEvent.type(await screen.findByLabelText('키 이름'), 'ci')
    await userEvent.selectOptions(screen.getByLabelText('키 모델'), 'm-a')
    await userEvent.click(screen.getByRole('button', { name: '발급' }))
    expect(await screen.findByText('sk-once')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: '닫기' }))
    await waitFor(() => expect(screen.queryByText('sk-once')).not.toBeInTheDocument())
  })
})

describe('usd', () => {
  it('아주 작은 금액도 0 으로 보이지 않는다', async () => {
    const { usd } = await import('./money')
    expect(usd(2.6e-5)).toBe('$0.000026')
    expect(usd(2e-5)).toBe('$0.000020')
    expect(usd(1e-7)).toBe('$0.00000010')
    expect(usd(0)).toBe('$0')
    expect(usd(0.0123)).toBe('$0.0123')
    expect(usd(12.345)).toBe('$12.35')
    expect(usd(null)).toBe('—')
  })
})

