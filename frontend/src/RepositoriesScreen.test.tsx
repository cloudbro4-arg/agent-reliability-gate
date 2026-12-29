import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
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

  it('GitHub App 설정이 없으면 설정 방법만 보여 주고, 설정돼 있으면 관리자만 연결 버튼을 본다', async () => {
    const repo = { id: 'r1', full_name: 'o/r', private: true, active: true, project: null, setup_pr_number: null }
    let configured = false
    vi.stubGlobal('fetch', vi.fn(async (url: string) => ({ ok: true, status: 200, json: async () => (url.endsWith('/github/repositories') ? { configured, repositories: configured ? [repo] : [] } : []) })))
    const first = render(<RepositoriesScreen slug="p1" />)
    await waitFor(() => expect(screen.getByText(/GitHub App 설정이 없습니다/)).toBeInTheDocument())
    first.unmount()
    configured = true
    render(<RepositoriesScreen slug="p1" role="admin" platformAdmin />)
    await waitFor(() => expect(screen.getByRole('button', { name: '이 프로젝트에 연결' })).toBeInTheDocument())
  })

  it('코멘트 링크의 저장소·PR 로 CI 실패 분류를 좁히고, 전체 보기로 푼다', async () => {
    window.history.replaceState({}, '', '/?tab=repositories&repo=o%2Fr&pr=3')
    const urls: string[] = []
    const failure = { id: 'f1', repo: 'o/r', pr_number: 3, job_name: 'build', label: 'compile_error', status: 'ok', evidence: 'e', human_review_needed: false, created_at: null }
    vi.stubGlobal('fetch', vi.fn(async (url: string) => {
      urls.push(url)
      return { ok: true, status: 200, json: async () => (url.endsWith('/github/repositories') ? { configured: true, repositories: [] } : url.includes('/github/failures') ? [failure] : []) }
    }))
    render(<RepositoriesScreen slug="p1" />)
    await waitFor(() => expect(screen.getByRole('link', { name: 'GitHub' })).toHaveAttribute('href', 'https://github.com/o/r/pull/3'))
    expect(urls.some((u) => u.endsWith('/github/failures?repo=o%2Fr&pr=3'))).toBe(true)
    fireEvent.click(screen.getByRole('button', { name: '전체 보기' }))
    await waitFor(() => expect(urls.some((u) => u.endsWith('/github/failures'))).toBe(true))
    window.history.replaceState({}, '', '/')
  })

  it('데이터셋 없이 시작 파일로 연결 PR 을 미리 본다', async () => {
    const repo = { id: 'r1', full_name: 'o/r', private: true, active: true, project: 'p1', setup_pr_number: null }
    const sent: unknown[] = []
    vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => {
      if (url.endsWith('/setup-pr/preview')) sent.push(JSON.parse(String(init?.body)))
      return { ok: true, status: 200, json: async () => (url.endsWith('/github/repositories') ? { configured: true, repositories: [repo] }
        : url.endsWith('/setup-pr/preview') ? { repo: 'o/r', public: false, files: [] } : []) }
    }))
    render(<RepositoriesScreen slug="p1" role="admin" />)
    await waitFor(() => screen.getByRole('combobox', { name: '케이스 출처' }))
    fireEvent.change(screen.getByRole('combobox', { name: '케이스 출처' }), { target: { value: 'summary' } })
    fireEvent.change(screen.getByRole('textbox', { name: '진입점' }), { target: { value: 'app:run' } })
    fireEvent.click(screen.getByRole('button', { name: '미리보기' }))
    await waitFor(() => expect(sent).toEqual([{ repository_id: 'r1', entry: 'app:run', task: 'summary', confirm_public_cases: false }]))
  })
})
