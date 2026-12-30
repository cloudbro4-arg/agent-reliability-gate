import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { api } from './api'
import type { MemberRow } from './api'
import { MembersScreen } from './MembersScreen'

afterEach(() => vi.restoreAllMocks())
const rows: MemberRow[] = [
  { subject: 'kim@example.com', role: 'admin', account: true, email: 'kim@example.com', display_name: '김', last_login_at: null },
  { subject: 'ci-org-repo', role: 'evaluator', account: false, email: null, display_name: null, last_login_at: null },
]
const user = { subject: 'lee@example.com', email: 'lee@example.com', display_name: null, platform_admin: false, must_change_password: true,
  last_login_at: null, temporary_password: 'temp-once-123' }

describe('멤버', () => {
  it('멤버와 웹 로그인 여부를 보이고, CI 키 주체는 로그인 없음으로 표시한다', async () => {
    vi.spyOn(api, 'members').mockResolvedValue(rows)
    render(<MembersScreen slug="p1" platformAdmin={false} />)
    expect(await screen.findByText('김 · kim@example.com')).toBeInTheDocument()
    expect(screen.getByText('없음(CI·자동화 키)')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '비밀번호 초기화' })).not.toBeInTheDocument()
    expect(screen.queryByRole('checkbox')).not.toBeInTheDocument()
  })

  it('역할을 바꾸고 멤버를 뺀다', async () => {
    vi.spyOn(api, 'members').mockResolvedValue(rows)
    const set = vi.spyOn(api, 'setMember').mockResolvedValue({ subject: 'ci-org-repo', role: 'viewer' })
    const rm = vi.spyOn(api, 'removeMember').mockResolvedValue({ removed: true })
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    render(<MembersScreen slug="p1" platformAdmin={false} />)
    await userEvent.selectOptions(await screen.findByLabelText('ci-org-repo 역할'), 'viewer')
    expect(set).toHaveBeenCalledWith('p1', 'ci-org-repo', 'viewer')
    await userEvent.click(screen.getAllByRole('button', { name: '빼기' })[1])
    expect(rm).toHaveBeenCalledWith('p1', 'ci-org-repo')
  })

  it('서버가 거절한 이유(마지막 관리자)를 보인다', async () => {
    vi.spyOn(api, 'members').mockResolvedValue(rows)
    vi.spyOn(api, 'removeMember').mockRejectedValue(new Error('마지막 관리자는 제거할 수 없다'))
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    render(<MembersScreen slug="p1" platformAdmin={false} />)
    await userEvent.click((await screen.findAllByRole('button', { name: '빼기' }))[0])
    expect(await screen.findByRole('alert')).toHaveTextContent('마지막 관리자')
  })

  it('플랫폼 관리자는 계정을 만들어 추가하고 임시 비밀번호를 한 번 본다', async () => {
    vi.spyOn(api, 'members').mockResolvedValue(rows)
    const create = vi.spyOn(api, 'createUser').mockResolvedValue(user)
    const set = vi.spyOn(api, 'setMember').mockResolvedValue({ subject: user.subject, role: 'evaluator' })
    render(<MembersScreen slug="p1" platformAdmin />)
    await userEvent.type(await screen.findByLabelText('팀원 이메일'), 'Lee@example.com')
    await userEvent.selectOptions(screen.getByLabelText('팀원 역할'), 'evaluator')
    await userEvent.click(screen.getByRole('button', { name: '추가' }))
    expect(create).toHaveBeenCalledWith('Lee@example.com', undefined)
    expect(set).toHaveBeenCalledWith('p1', 'lee@example.com', 'evaluator')
    expect(await screen.findByText('temp-once-123')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: '닫기' }))
    await waitFor(() => expect(screen.queryByText('temp-once-123')).not.toBeInTheDocument())
  })

  it('계정 만들기를 끄면 기존 식별자를 멤버로만 추가한다', async () => {
    vi.spyOn(api, 'members').mockResolvedValue(rows)
    const create = vi.spyOn(api, 'createUser')
    const set = vi.spyOn(api, 'setMember').mockResolvedValue({ subject: 'park', role: 'viewer' })
    render(<MembersScreen slug="p1" platformAdmin />)
    await userEvent.click(await screen.findByRole('checkbox'))
    await userEvent.type(screen.getByLabelText('팀원 이메일'), 'park')
    await userEvent.click(screen.getByRole('button', { name: '추가' }))
    expect(create).not.toHaveBeenCalled()
    expect(set).toHaveBeenCalledWith('p1', 'park', 'viewer')
  })
})
