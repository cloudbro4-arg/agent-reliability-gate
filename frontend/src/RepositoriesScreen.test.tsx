import { cleanup, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { TrendPoint } from './api'
import { prUrl, RepositoriesScreen, segments } from './RepositoriesScreen'

afterEach(() => { cleanup(); vi.unstubAllGlobals() })
const point = (correctness: number | null, digest = 'a'): TrendPoint =>
  ({ at: '2026-12-28T00:00:00Z', pr_number: 1, decision: 'pass', correctness, tokens: null, cost: null, dataset_digest: digest, policy_version: '1' })

describe('RepositoriesScreen', () => {
  it('검증된 값으로만 GitHub 주소를 만든다', () => {
    expect(prUrl('o/r', 3)).toBe('https://github.com/o/r/pull/3')
    expect(prUrl('javascript:alert(1)', 3)).toBeNull()
    expect(prUrl('o/r', null)).toBeNull()
  })

  it('데이터셋이 바뀌거나 값이 없으면 선을 끊는다', () => {
    expect(segments([point(1), point(0.9), point(0.8, 'b'), point(null, 'b'), point(0.7, 'b')], 'correctness'))
      .toEqual([[[0, 1], [1, 0.9]], [[2, 0.8]], [[4, 0.7]]])
  })

  it('기록이 없으면 무엇을 해야 하는지 알려 준다', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => ({ ok: true, status: 200, json: async () => [] })))
    render(<RepositoriesScreen slug="p1" />)
    await waitFor(() => expect(screen.getByRole('heading', { name: '기록 없음' })).toBeInTheDocument())
  })
})
