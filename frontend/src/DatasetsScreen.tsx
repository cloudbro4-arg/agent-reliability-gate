import { useEffect, useState } from 'react'
import { api } from './api'
import type { DatasetRow } from './api'
import { parseLabels, previewCases, readText } from './datasetFiles'
import { EmptyLine, PageHeader, Panel, Split } from './layout'

const errText = (e: unknown) => (e instanceof Error ? e.message : String(e))

/** 데이터셋 올리기(evaluator 이상)와 승인(approver 이상) (#505 #511). */
export function DatasetsScreen({ slug, role }: { slug: string; role: string }) {
  const [rows, setRows] = useState<DatasetRow[] | null>(null)
  const [error, setError] = useState('')
  const canUpload = role === 'evaluator' || role === 'approver' || role === 'admin'
  const canApprove = role === 'approver' || role === 'admin'
  const load = () => { api.datasets(slug).then((d) => { setRows(d); setError('') }).catch((e) => setError(errText(e))) }
  useEffect(load, [slug])
  return (
    <div className="stack">
      <PageHeader eyebrow="DATASETS" title="데이터셋" desc="케이스 파일(줄마다 id·category·evidence·expected_root_cause)과 라벨 집합을 올리고 승인합니다. 라벨 집합은 만든 뒤에 바꿀 수 없습니다." />
      {error && <p role="alert" className="muted">{error}</p>}
      <Split ratio="3-2">
        <Panel title="등록된 데이터셋" id="ds-list" flush>
          {rows && rows.length === 0 && <EmptyLine>아직 데이터셋이 없습니다.</EmptyLine>}
          {rows && rows.length > 0 && (
            <table className="ds-table">
              <thead><tr><th>이름</th><th>건수</th><th>라벨</th><th>승인</th></tr></thead>
              <tbody>
                {rows.map((d) => <Row key={d.id} slug={slug} d={d} canApprove={canApprove} onDone={load} />)}
              </tbody>
            </table>
          )}
        </Panel>
        <Panel title="올리기" id="ds-upload">
          {canUpload ? <UploadForm slug={slug} onDone={load} /> : <EmptyLine>evaluator 이상이 올릴 수 있습니다.</EmptyLine>}
        </Panel>
      </Split>
    </div>
  )
}

function Row({ slug, d, canApprove, onDone }: { slug: string; d: DatasetRow; canApprove: boolean; onDone: () => void }) {
  const [text, setText] = useState('')
  const [msg, setMsg] = useState('')
  const approved = d.approved_valid ?? d.approved
  const run = async (fn: () => Promise<unknown>) => { try { await fn(); setText(''); setMsg(''); onDone() } catch (e) { setMsg(errText(e)) } }
  return (
    <tr>
      <td>{d.name}@{d.version}</td>
      <td>{d.n_cases}</td>
      <td>
        {d.labels ? `${d.labels.length}개` : '없음'}
        {!d.labels && canApprove && (
          <form className="cmp-form" onSubmit={(e) => { e.preventDefault(); void run(() => api.setDatasetLabels(slug, d.id, text.split(',').map((x) => x.trim()).filter(Boolean))) }}>
            <label>라벨(쉼표) <input aria-label={`${d.name} 라벨`} value={text} onChange={(e) => setText(e.target.value)} /></label>
            <button type="submit" disabled={!text.trim()}>한 번 등록</button>
          </form>
        )}
      </td>
      <td>
        {approved ? `승인(${d.approved_by ?? ''})` : '미승인'}
        {!approved && canApprove && d.labels && (
          <form className="cmp-form" onSubmit={(e) => { e.preventDefault(); void run(() => api.approveDataset(slug, d.id, text.trim())) }}>
            <label>근거 <input aria-label={`${d.name} 승인 근거`} value={text} onChange={(e) => setText(e.target.value)} /></label>
            <button type="submit" disabled={text.trim().length < 3}>승인</button>
          </form>
        )}
        {msg && <p role="alert" className="muted">{msg}</p>}
      </td>
    </tr>
  )
}

function UploadForm({ slug, onDone }: { slug: string; onDone: () => void }) {
  const [name, setName] = useState('')
  const [version, setVersion] = useState('v1')
  const [cases, setCases] = useState('')
  const [labelsText, setLabelsText] = useState<string | null>(null)
  const [confirmed, setConfirmed] = useState(false)
  const [msg, setMsg] = useState('')
  const [busy, setBusy] = useState(false)
  const preview = cases ? previewCases(cases) : null
  const fromFile = labelsText === null ? null : parseLabels(labelsText)
  const labels = fromFile ?? (preview ? preview.byLabel.map(([l]) => l) : [])
  const needConfirm = labelsText === null
  const valid = name.trim() && version.trim() && preview && !preview.error && labels.length > 0 && (labelsText === null ? confirmed : fromFile !== null)
  const pick = (set: (t: string) => void) => (e: React.ChangeEvent<HTMLInputElement>) => {
    const f = e.target.files?.[0]
    if (f) readText(f).then(set).catch((x) => setMsg(errText(x)))
  }
  const submit = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!valid) return
    setBusy(true)
    try {
      const d = await api.importDataset(slug, { name: name.trim(), version: version.trim(), cases_jsonl: cases, labels, eval_profile: 'classification' })
      setMsg(`${d.name}@${d.version} 을 ${d.n_cases}건으로 만들었습니다. 승인 전입니다.`)
      onDone()
    } catch (x) { setMsg(errText(x)) } finally { setBusy(false) }
  }
  return (
    <form className="run-form" onSubmit={submit} aria-label="데이터셋 올리기">
      <label>이름 <input aria-label="데이터셋 이름" value={name} onChange={(e) => setName(e.target.value)} required /></label>
      <label>버전 <input aria-label="데이터셋 버전" value={version} onChange={(e) => setVersion(e.target.value)} required /></label>
      <label>cases.jsonl <input aria-label="케이스 파일" type="file" accept=".jsonl,.txt" onChange={pick(setCases)} /></label>
      <label>labels.json <input aria-label="라벨 파일" type="file" accept=".json" onChange={pick((t) => { setLabelsText(t); setConfirmed(false) })} /></label>
      {preview && (preview.error
        ? <p role="alert" className="muted">{preview.error}</p>
        : <p className="muted" data-testid="preview">{preview.count}건 · {preview.byLabel.map(([l, n]) => `${l} ${n}`).join(', ')}</p>)}
      {labelsText !== null && fromFile === null && <p role="alert" className="muted">labels.json 은 문자열 배열이어야 합니다.</p>}
      {needConfirm && preview && !preview.error && (
        <label className="check"><input type="checkbox" checked={confirmed} onChange={(e) => setConfirmed(e.target.checked)} /> 라벨 파일 없이, 정답에 나온 {labels.length}개를 라벨 집합으로 씁니다</label>
      )}
      <button type="submit" disabled={!valid || busy}>올리기</button>
      {msg && <p role="status" className="muted">{msg}</p>}
    </form>
  )
}
