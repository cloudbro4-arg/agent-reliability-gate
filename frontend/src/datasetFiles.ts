// 업로드 전에 화면에서 보여 줄 요약. 검증의 기준은 서버이고 여기서는 건수와 라벨 분포만 센다.
export interface CasesPreview { count: number; byLabel: [string, number][]; error: string }

export function previewCases(text: string): CasesPreview {
  const counts = new Map<string, number>()
  let count = 0
  const lines = text.split('\n')
  for (let i = 0; i < lines.length; i++) {
    if (!lines[i].trim()) continue
    try {
      const row = JSON.parse(lines[i]) as { expected_root_cause?: unknown }
      const label = typeof row.expected_root_cause === 'string' ? row.expected_root_cause.trim() : ''
      if (label) counts.set(label, (counts.get(label) ?? 0) + 1)
      count++
    } catch { return { count: 0, byLabel: [], error: `${i + 1}번째 줄이 JSON 이 아닙니다` } }
  }
  return { count, byLabel: [...counts], error: count ? '' : '케이스가 없습니다' }
}

export function parseLabels(text: string): string[] | null {
  try {
    const v = JSON.parse(text) as unknown
    return Array.isArray(v) && v.length > 0 && v.every((x) => typeof x === 'string' && x !== '') ? (v as string[]) : null
  } catch { return null }
}

export function readText(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const r = new FileReader()
    r.onload = () => resolve(String(r.result))
    r.onerror = () => reject(new Error('파일을 읽지 못했습니다'))
    r.readAsText(file)
  })
}
