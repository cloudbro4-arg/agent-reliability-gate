import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { DatasetsScreen } from './DatasetsScreen'
import { previewCases, parseLabels } from './datasetFiles'
import { ProjectSetup } from './ProjectSetup'
import { PromptsScreen } from './PromptsScreen'

const respond = (body: unknown) => ({ ok: true, status: 200, json: async () => body })
afterEach(() => { cleanup(); vi.unstubAllGlobals() })

describe('datasetFiles', () => {
  it('건수와 라벨 분포를 세고 잘못된 줄 번호를 알린다', () => {
    expect(previewCases('{"expected_root_cause":"a"}\n{"expected_root_cause":"a"}\n{}\n')).toEqual({ count: 3, byLabel: [['a', 2]], error: '' })
    expect(previewCases('{}\nnope\n').error).toContain('2번째')
    expect(parseLabels('["a"]')).toEqual(['a'])
    expect(parseLabels('{"a":1}')).toBeNull()
  })
})

describe('ProjectSetup', () => {
  it('식별자 형식이 맞을 때만 만들고 결과를 알린다', async () => {
    const fetch = vi.fn(async () => respond({ id: '1', slug: 'demo', name: '데모' }))
    vi.stubGlobal('fetch', fetch)
    const onCreated = vi.fn()
    render(<ProjectSetup onCreated={onCreated} />)
    fireEvent.change(screen.getByLabelText('프로젝트 이름'), { target: { value: '데모' } })
    fireEvent.change(screen.getByLabelText('프로젝트 식별자'), { target: { value: 'Bad Slug' } })
    expect(screen.getByRole('button', { name: '만들기' })).toBeDisabled()
    fireEvent.change(screen.getByLabelText('프로젝트 식별자'), { target: { value: 'demo' } })
    fireEvent.click(screen.getByRole('button', { name: '만들기' }))
    await waitFor(() => expect(onCreated).toHaveBeenCalledWith('demo'))
  })
})

describe('DatasetsScreen', () => {
  it('라벨 파일이 없으면 라벨 집합 확인을 받아야 올릴 수 있다', async () => {
    const calls: [string, unknown][] = []
    vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => {
      if (init?.method === 'POST') { calls.push([url, JSON.parse(String(init.body))]); return respond({ name: 'd', version: 'v1', n_cases: 1 }) }
      return respond([])
    }))
    render(<DatasetsScreen slug="p1" role="evaluator" />)
    fireEvent.change(screen.getByLabelText('데이터셋 이름'), { target: { value: 'd' } })
    const file = new File(['{"case_id":"1","expected_root_cause":"a"}\n'], 'cases.jsonl')
    fireEvent.change(screen.getByLabelText('케이스 파일'), { target: { files: [file] } })
    await waitFor(() => expect(screen.getByTestId('preview')).toHaveTextContent('1건'))
    expect(screen.getByRole('button', { name: '올리기' })).toBeDisabled()
    fireEvent.click(screen.getByRole('checkbox'))
    fireEvent.click(screen.getByRole('button', { name: '올리기' }))
    await waitFor(() => expect(calls).toHaveLength(1))
    expect(calls[0][0]).toContain('/datasets/import')
    expect(calls[0][1]).toMatchObject({ labels: ['a'], eval_profile: 'classification' })
  })

  it('viewer 에게는 올리기 폼이 없다', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => respond([])))
    render(<DatasetsScreen slug="p1" role="viewer" />)
    await waitFor(() => expect(screen.getByText('아직 데이터셋이 없습니다.')).toBeInTheDocument())
    expect(screen.queryByRole('form', { name: '데이터셋 올리기' })).toBeNull()
  })
})

describe('PromptsScreen', () => {
  it('입력 자리 표시자가 없으면 경고한다', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => respond([])))
    render(<PromptsScreen slug="p1" role="evaluator" />)
    fireEvent.change(screen.getByLabelText('프롬프트 본문'), { target: { value: '분류해' } })
    expect(screen.getByRole('alert')).toHaveTextContent('자리 표시자')
    fireEvent.change(screen.getByLabelText('프롬프트 본문'), { target: { value: '분류해 {LOG}' } })
    expect(screen.queryByRole('alert')).toBeNull()
  })
})
