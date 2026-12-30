import type { ApiEnvelope } from '@/types/api'
import request from './request'

export const layoutScopes = { thesis: '毕业论文', opening: '开题报告', midterm: '中期报告', final: '终期材料', practice: '练习报告' }
export const layoutTargets = { body: '正文', h1: '一级标题', h2: '二级标题', h3: '三级标题', page: '页面', outline: '标题层级' }
export type LayoutScope = keyof typeof layoutScopes
export type LayoutTarget = keyof typeof layoutTargets
export type LayoutRule = {
  target: LayoutTarget
  clause: string
  font?: string
  size?: number
  spacing?: number
  spacing_unit?: 'multiple' | 'pt'
  top?: number
  bottom?: number
  left?: number
  right?: number
  continuous?: boolean
}
export type Standard = {
  active: boolean
  source: string
  version: string
  revision?: string
  rules: LayoutRule[]
}
export type LayoutRequest = { source: string; file_id: number; document_id?: number }
export type Measurement = {
  target: string
  field: string
  status: 'match' | 'mismatch' | 'measured' | 'unknown'
  clause: string | null
  expected: string | null
  observed: { value: string; count: number; locations: string[]; matches: boolean | null }[]
  more_values: number
}
export type LayoutResult = {
  file_id: number
  file_name: string
  scope: string
  standard: Pick<Standard, 'source' | 'version' | 'revision'> | null
  structure: Record<string, number>
  outline: { level: number | null; title: string; location: string }[]
  measurements: Measurement[]
  notes: string[]
}

export const layoutApi = {
  get: (scope: LayoutScope) => request.get<unknown, ApiEnvelope<Standard | null>>(`/admin/layout-standards/${scope}`),
  save: (scope: LayoutScope, data: Standard) => request.put<unknown, ApiEnvelope<Standard>>(`/admin/layout-standards/${scope}`, data),
  check: (data: LayoutRequest, signal: AbortSignal) =>
    request.post<unknown, ApiEnvelope<LayoutResult>>('/ai/layout/check', data, { signal, timeout: 90000 }),
}
