import { useEffect, useState } from 'react'
import { api } from './api'
import type { PromptRow } from './api'
import { EmptyLine, PageHeader, Panel, Split } from './layout'

const errText = (e: unknown) => (e instanceof Error ? e.message : String(e))

/** 프롬프트 새 버전 등록(evaluator 이상)과 본문 보기(#505). */
export function PromptsScreen({ slug, role }: { slug: string; role: string }) {
  const [rows, setRows] = useState<PromptRow[] | null>(null)
  const [name, setName] = useState('')
  const [body, setBody] = useState('')
  const [open, setOpen] = useState('')
  const [msg, setMsg] = useState('')
  const canWrite = role === 'evaluator' || role === 'approver' || role === 'admin'
  const load = () => { api.prompts(slug).then(setRows).catch((e) => setMsg(errText(e))) }
  useEffect(load, [slug])
  const noPlaceholder = body !== '' && !body.includes('{LOG}') && !body.includes('{evidence}')
  const submit = async (e: React.FormEvent) => {
    e.preventDefault()
    try {
      const p = await api.createPrompt(slug, name.trim(), body)
      setMsg(`${p.name}@v${p.version} 을 등록했습니다.`)
      setBody('')
      load()
    } catch (x) { setMsg(errText(x)) }
  }
  return (
    <div className="stack">
      <PageHeader eyebrow="PROMPTS" title="프롬프트" desc="버전은 바꿀 수 없고 새 버전을 추가합니다. 입력이 들어갈 자리는 {LOG} 또는 {evidence} 입니다." />
      <Split ratio="3-2">
        <Panel title="등록된 버전" id="pr-list">
          {rows && rows.length === 0 && <EmptyLine>아직 프롬프트가 없습니다.</EmptyLine>}
          <ul className="check-list">
            {(rows ?? []).map((p) => (
              <li key={p.id}>
                <button type="button" className="btn-ghost" aria-expanded={open === p.id} onClick={() => setOpen(open === p.id ? '' : p.id)}>{p.name}@v{p.version}</button>
                {open === p.id && <pre>{p.body}</pre>}
              </li>
            ))}
          </ul>
        </Panel>
        <Panel title="새 버전" id="pr-new">
          {canWrite ? (
            <form className="run-form" onSubmit={submit} aria-label="프롬프트 등록">
              <label>이름 <input aria-label="프롬프트 이름" value={name} onChange={(e) => setName(e.target.value)} required /></label>
              <label>본문 <textarea aria-label="프롬프트 본문" rows={8} value={body} onChange={(e) => setBody(e.target.value)} required /></label>
              {noPlaceholder && <p role="alert" className="muted">자리 표시자가 없어 케이스 입력이 프롬프트에 들어가지 않습니다.</p>}
              <button type="submit" disabled={!name.trim() || !body.trim()}>등록</button>
              {msg && <p role="status" className="muted">{msg}</p>}
            </form>
          ) : <EmptyLine>evaluator 이상이 등록할 수 있습니다.</EmptyLine>}
        </Panel>
      </Split>
    </div>
  )
}
