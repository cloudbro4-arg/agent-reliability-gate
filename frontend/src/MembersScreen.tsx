import { useCallback, useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import { api } from './api'
import type { MemberRole, MemberRow } from './api'
import { EmptyLine, Panel } from './layout'

const errText = (e: unknown) => (e instanceof Error ? e.message : String(e))
const ROLES: [MemberRole, string][] = [
  ['viewer', '보기'], ['evaluator', '평가 실행'], ['approver', '승인'], ['admin', '관리'],
]
const when = (x: string | null) => (x ? new Date(x).toLocaleString('ko-KR') : '없음')

/** 팀원과 역할(#558). 프로젝트 관리자만 연다. 로그인 계정 생성·비밀번호 초기화는 플랫폼 관리자만 할 수 있다. */
export function MembersScreen({ slug, platformAdmin }: { slug: string; platformAdmin: boolean }) {
  const [rows, setRows] = useState<MemberRow[] | null>(null)
  const [msg, setMsg] = useState('')
  const [secret, setSecret] = useState<{ subject: string; password: string } | null>(null)

  const load = useCallback(async () => {
    try { setRows(await api.members(slug)); setMsg('') } catch (e) { setMsg(errText(e)) }
  }, [slug])
  useEffect(() => { void load() }, [load])

  const act = async (fn: () => Promise<unknown>) => {
    try { await fn(); await load() } catch (e) { setMsg(errText(e)) }
  }
  const changeRole = (m: MemberRow, role: MemberRole) => act(() => api.setMember(slug, m.subject, role))
  const remove = (m: MemberRow) => {
    if (!window.confirm(`${m.subject} 을(를) 이 프로젝트에서 뺄까요? 이 사람의 키도 이 프로젝트에는 더 쓸 수 없습니다.`)) return
    void act(() => api.removeMember(slug, m.subject))
  }
  const reset = (m: MemberRow) => {
    if (!window.confirm(`${m.subject} 의 비밀번호를 초기화할까요? 지금 로그인한 세션은 끊깁니다.`)) return
    void act(async () => { const u = await api.resetUserPassword(m.subject); setSecret({ subject: u.subject, password: u.temporary_password }) })
  }

  return (
    <>
      {msg && <p role="alert" className="error">{msg}</p>}
      {secret && <TempPassword {...secret} onClose={() => setSecret(null)} />}
      <Panel title="멤버">
        {rows === null ? <p className="muted" role="status">불러오는 중…</p> : rows.length === 0 ? <EmptyLine>멤버가 없습니다.</EmptyLine> : (
          <table className="cases">
            <thead><tr><th>멤버</th><th>웹 로그인</th><th>최근 로그인</th><th>역할</th><th /></tr></thead>
            <tbody>
              {rows.map((m) => (
                <tr key={m.subject}>
                  <td>{m.display_name ? `${m.display_name} · ` : ''}{m.subject}</td>
                  <td>{m.account ? '있음' : <span className="muted">없음(CI·자동화 키)</span>}</td>
                  <td>{m.account ? when(m.last_login_at) : '—'}</td>
                  <td>
                    <select aria-label={`${m.subject} 역할`} value={m.role} onChange={(e) => void changeRole(m, e.target.value as MemberRole)}>
                      {ROLES.map(([v, t]) => <option key={v} value={v}>{t}</option>)}
                    </select>
                  </td>
                  <td>
                    {platformAdmin && m.account && <button type="button" className="btn-ghost" onClick={() => reset(m)}>비밀번호 초기화</button>}
                    <button type="button" className="btn-ghost" onClick={() => remove(m)}>빼기</button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        <p className="note">보기: 결과만 봄 · 평가 실행: 데이터셋·실행·비교 · 승인: 승인과 예외 승인 · 관리: 멤버·저장소·키·예산. 마지막 관리자는 빼거나 낮출 수 없습니다.</p>
      </Panel>
      <Panel title="팀원 추가">
        <AddMember slug={slug} platformAdmin={platformAdmin} onSecret={setSecret} onDone={load} />
      </Panel>
    </>
  )
}

function AddMember({ slug, platformAdmin, onSecret, onDone }: {
  slug: string; platformAdmin: boolean; onSecret: (s: { subject: string; password: string }) => void; onDone: () => Promise<void>
}) {
  const [email, setEmail] = useState('')
  const [name, setName] = useState('')
  const [role, setRole] = useState<MemberRole>('viewer')
  const [account, setAccount] = useState(platformAdmin)
  const [msg, setMsg] = useState('')
  const [busy, setBusy] = useState(false)
  const submit = async (e: FormEvent) => {
    e.preventDefault()
    setBusy(true); setMsg('')
    try {
      let subject = email.trim()
      if (account) {
        const u = await api.createUser(subject, name.trim() || undefined)
        subject = u.subject
        onSecret({ subject, password: u.temporary_password })
      }
      await api.setMember(slug, subject, role)
      setEmail(''); setName(''); await onDone()
    } catch (x) { setMsg(errText(x)) } finally { setBusy(false) }
  }
  return (
    <form className="run-form" onSubmit={submit} aria-label="팀원 추가">
      <label>이메일 <input aria-label="팀원 이메일" value={email} onChange={(e) => setEmail(e.target.value)} maxLength={200} required /></label>
      {account && <label>이름 <input aria-label="팀원 이름" value={name} onChange={(e) => setName(e.target.value)} maxLength={200} placeholder="선택" /></label>}
      <label>역할 <select aria-label="팀원 역할" value={role} onChange={(e) => setRole(e.target.value as MemberRole)}>
        {ROLES.map(([v, t]) => <option key={v} value={v}>{t}</option>)}
      </select></label>
      {platformAdmin && (
        <label className="check"><input type="checkbox" checked={account} onChange={(e) => setAccount(e.target.checked)} /> 로그인 계정도 만들기(임시 비밀번호 발급)</label>
      )}
      <button type="submit" disabled={busy || !email.trim()}>추가</button>
      {!platformAdmin && <p className="note">로그인 계정이 없는 사람은 플랫폼 관리자가 먼저 계정을 만들어야 합니다.</p>}
      {msg && <p role="alert" className="muted">{msg}</p>}
    </form>
  )
}

function TempPassword({ subject, password, onClose }: { subject: string; password: string; onClose: () => void }) {
  return (
    <div role="status" className="gw-issued">
      <p><strong>{subject} 의 임시 비밀번호입니다. 지금만 보입니다.</strong> 팀원에게 안전한 경로로 전달하세요. 첫 로그인 때 새 비밀번호로 바꿉니다.</p>
      <pre>{password}</pre>
      <button type="button" className="btn-ghost" onClick={onClose}>닫기</button>
    </div>
  )
}
