import { useState } from 'react'
import { api } from './api'
import { Panel } from './layout'

const errText = (e: unknown) => (e instanceof Error ? e.message : String(e))
const SLUG = /^[a-z0-9][a-z0-9-]{0,62}$/

/** 프로젝트 만들기(#505, 플랫폼 관리자만). */
export function ProjectSetup({ onCreated, title = '첫 프로젝트 만들기' }: { onCreated: (slug: string) => void; title?: string }) {
  const [name, setName] = useState('')
  const [slug, setSlug] = useState('')
  const [msg, setMsg] = useState('')
  const [busy, setBusy] = useState(false)
  const valid = name.trim() !== '' && SLUG.test(slug)
  const submit = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!valid) return
    setBusy(true)
    try { const p = await api.createProject(slug, name.trim()); setMsg(''); onCreated(p.slug) } catch (err) { setMsg(errText(err)) } finally { setBusy(false) }
  }
  return (
    <Panel title={title} id="new-project">
      <form className="run-form" onSubmit={submit} aria-label="프로젝트 만들기">
        <label>이름 <input aria-label="프로젝트 이름" value={name} onChange={(e) => setName(e.target.value)} placeholder="예: 고객 문의 분류" required /></label>
        <label>식별자 <input aria-label="프로젝트 식별자" value={slug} onChange={(e) => setSlug(e.target.value)} placeholder="영소문자·숫자·-" required /></label>
        <button type="submit" disabled={!valid || busy}>만들기</button>
        {msg && <p role="alert" className="muted">{msg}</p>}
      </form>
    </Panel>
  )
}
