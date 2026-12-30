import type { AxiosRequestConfig } from 'axios'
import request from './request'
import { clampPageSize, type AiDocument, type AiDocumentType, type ApiEnvelope, type PageResult, type RetrievalResult, type PracticeAdvance, type PracticeMaterialKind, type PracticeReport, type PracticeSessionDetail, type PracticeSpeechCapabilities, type PracticeStart, type SuperAgentCapabilities, type UploadPolicy, type UploadResult } from '@/types/api'

// The live room handles failures through its own accessible audio/video controls.
function oralRequest(signal?: AbortSignal, retryOralRateLimit = true): AxiosRequestConfig & { _silent: boolean; _retryOralRateLimit: boolean } {
  return { signal, _silent: true, _retryOralRateLimit: retryOralRateLimit }
}

export const aiApi = {
  /**
   * P3: GET /ai/documents 已改为 page/size 分页(size ≤ 100)，返回 { items, page, page_size, total }。
   * 注意后端这里的分页参数名是 size(不是 page_size)，且 size 上限 100。
   */
  listDocuments: (page = 1, size = 20, signal?: AbortSignal) =>
    request.get<unknown, ApiEnvelope<PageResult<AiDocument>>>('/ai/documents', {
      signal,
      params: { page: Math.max(1, Math.floor(page) || 1), size: clampPageSize(size) },
    }),
  ragConfig: () => request.get('/ai/rag/config'),
  superAgentCapabilities: () =>
    request.get<unknown, ApiEnvelope<SuperAgentCapabilities>>('/ai/super-agent/capabilities'),
  indexDocument: (id: number) => request.post(`/ai/documents/${id}/index`),
  documentStatus: (id: number) => request.get(`/ai/documents/${id}/status`),
  documentChunks: (id: number, params?: { page?: number; size?: number; keyword?: string }) =>
    request.get(`/ai/documents/${id}/chunks`, { params }),
  deleteDocument: (id: number) =>
    request.delete<unknown, ApiEnvelope<{ document_id: number; deleted_chunks: number }>>(`/ai/documents/${id}`),
  indexReports: () => request.post<unknown, ApiEnvelope<{ indexed: number; failed_document_ids: number[]; partial_document_ids?: number[]; queued_document_ids?: number[] }>>('/ai/documents/index-reports'),
  /**
   * document_types 在后端是枚举强校验(list[AIDocumentType])，传非法值直接 42200，
   * 所以这里只允许枚举值；undefined 表示不过滤。
   */
  ragQuery: (data: { query: string; top_k?: number; document_types?: AiDocumentType[] }, signal?: AbortSignal) =>
    request.post<unknown, ApiEnvelope<RetrievalResult>>('/ai/rag/query', data, { signal }),
  uploadPracticeMaterial: (kind: PracticeMaterialKind, file: File) => {
    const body = new FormData()
    body.append('file', file)
    return request.post('/ai/defense/materials', body, { params: { kind } })
  },
  generateQuestions: (questionCount: number, signal?: AbortSignal) =>
    request.post('/ai/defense/questions/generate', { question_count: questionCount }, { ...oralRequest(signal), timeout: 240000 }),
  createSession: (questionCount: number, questionIds?: number[], signal?: AbortSignal) =>
    request.post(`/ai/defense/sessions?question_count=${questionCount}`, questionIds ? { question_ids: questionIds } : undefined, oralRequest(signal)),
  startLive: (requestId: string, questionCount: number, signal: AbortSignal) =>
    request.post<unknown, ApiEnvelope<PracticeStart>>('/ai/defense/live/start',
      { request_id: requestId, question_count: questionCount }, { ...oralRequest(signal), timeout: 15000 }),
  advanceLive: (id: number, data: { turn_no: number; answer: string }, signal: AbortSignal) =>
    request.post<unknown, ApiEnvelope<PracticeAdvance>>(`/ai/defense/sessions/${id}/live/advance`, data, { ...oralRequest(signal), timeout: 15000 }),
  speechCapabilities: (signal: AbortSignal) =>
    request.get<unknown, ApiEnvelope<PracticeSpeechCapabilities>>('/ai/defense/speech-capabilities',
      { ...oralRequest(signal, false), timeout: 10000 }),
  startSession: (id: number, signal?: AbortSignal) => request.post(`/ai/defense/sessions/${id}/start`, undefined, oralRequest(signal)),
  answer: (id: number, data: { question: string; answer: string }, signal?: AbortSignal) =>
    request.post(`/ai/defense/sessions/${id}/answer`, data, oralRequest(signal)),
  next: (id: number, signal?: AbortSignal) => request.post(`/ai/defense/sessions/${id}/next`, undefined, oralRequest(signal)),
  sessions: () => request.get('/ai/defense/sessions'),
  sessionDetail: (id: number, signal?: AbortSignal) => request.get<unknown, ApiEnvelope<PracticeSessionDetail>>(`/ai/defense/sessions/${id}`, oralRequest(signal)),
  report: (id: number, signal?: AbortSignal) =>
    request.get<unknown, ApiEnvelope<PracticeReport>>(`/ai/defense/sessions/${id}/report`, { ...oralRequest(signal), timeout: 15000 }),
  retryReport: (id: number, signal: AbortSignal) =>
    request.post(`/ai/defense/sessions/${id}/report/retry`, undefined, oralRequest(signal)),
  analyseProgress: (studentId: number) => request.post(`/ai/progress/student/${studentId}/analyse`),
  precheck: (data: { stage: string; content?: Record<string, string>; report_id?: number; version?: number; file_id?: number }, signal?: AbortSignal) => {
    const options = { signal, _silent: true }
    return request.post('/ai/precheck', data, options)
  },
  terminologySpec: () => request.get('/ai/terminology-spec'),
  terminologyCheck: (data: { fields: Record<string, string>; field_labels?: Record<string, string> }) =>
    request.post('/ai/terminology-check', data),
  listConversations: () => request.get('/ai/conversations'),
  createConversation: (data?: { title?: string; type?: string }) =>
    request.post('/ai/conversations', data ?? {}),
  renameConversation: (id: number, title: string) =>
    request.patch(`/ai/conversations/${id}`, { title }),
  deleteConversation: (id: number) =>
    request.delete(`/ai/conversations/${id}`),
  conversationMessages: (id: number) =>
    request.get(`/ai/conversations/${id}/messages`),
}

/** 知识准备和练习选材都需要遍历本人的全部分页。 */
export async function listKnowledgeMaterials(signal?: AbortSignal): Promise<AiDocument[]> {
  const all: AiDocument[] = []
  for (let page = 1; ; page++) {
    const { data } = await aiApi.listDocuments(page, 100, signal)
    all.push(...data.items)
    if (all.length >= data.total || !data.items.length) return all
  }
}

export const dashboardApi = {
  home: () => request.get('/dashboard/home'),
  stats: () => request.get('/dashboard/stats'),
  analytics: () => request.get('/dashboard/analytics'),
  adminActivity: (params?: Record<string, unknown>, signal?: AbortSignal) =>
    request.get('/dashboard/admin-activity', { params, signal }),
  teacherActivity: () => request.get('/dashboard/teacher-activity'),
}

export interface AnnouncementItem {
  id: number
  title: string
  content: string
  priority: 'NORMAL' | 'IMPORTANT' | 'URGENT'
  priority_cn: string
  status: 'DRAFT' | 'PUBLISHED' | 'OFFLINE'
  publisher_name: string | null
  publish_time: string | null
  expire_time: string | null
}

/** P7-A: POST/PUT /admin/announcements 支持 status(DRAFT|PUBLISHED, 缺省 PUBLISHED) */
export interface AnnouncementPayload {
  title: string
  content: string
  priority?: 'NORMAL' | 'IMPORTANT' | 'URGENT'
  expire_time?: string | null
  status?: 'DRAFT' | 'PUBLISHED'
  [key: string]: unknown
}

export const announcementApi = {
  list: (params: Record<string, unknown>) => request.get('/announcements', { params }),
  detail: (id: number) => request.get(`/announcements/${id}`),
  adminList: (params: Record<string, unknown>) => request.get('/admin/announcements', { params }),
  /** 传 status: 'DRAFT' 保存为草稿, 缺省 = 直接发布 */
  create: (data: AnnouncementPayload) => request.post('/admin/announcements', data),
  /**
   * 注意: 已发布的公告不能改回草稿(后端 40003「公告已发布, 不能退回草稿」),
   * 下线请调用 remove() —— 它的语义是 transition(offline) 而非物理删除。
   */
  update: (id: number, data: AnnouncementPayload) => request.put(`/admin/announcements/${id}`, data),
  /** 语义 = 下线(OFFLINE), 不是物理删除 */
  remove: (id: number) => request.delete(`/admin/announcements/${id}`),
}

export const notificationApi = {
  list: (params: Record<string, unknown>, signal?: AbortSignal) => {
    const options = { params, signal, _silent: true }
    return request.get('/notifications', options)
  },
  markRead: (id: number) => request.post(`/notifications/${id}/read`),
  markAllRead: () => request.post('/notifications/read-all'),
}

export const userAdminApi = {
  list: (role: string, params: Record<string, unknown>, signal?: AbortSignal) =>
    request.get(`/admin/users/${role}`, { params, signal }),
  summary: (role: string, signal?: AbortSignal) => request.get(`/admin/users/${role}/summary`, { signal }),
  create: (role: string, data: Record<string, unknown>) => request.post(`/admin/users/${role}`, data),
  update: (role: string, id: number, data: Record<string, unknown>) => request.put(`/admin/users/${role}/${id}`, data),
  remove: (role: string, id: number) => request.delete(`/admin/users/${role}/${id}`),
  downloadImportTemplate: (role: 'STUDENT' | 'TEACHER') =>
    request.get('/admin/users/import-template', { params: { role }, responseType: 'blob' }),
  batchImport: (role: 'STUDENT' | 'TEACHER', file: File, dryRun: boolean) => {
    const form = new FormData()
    form.append('file', file)
    return request.post('/admin/users/batch-import', form, {
      params: { role, dry_run: dryRun },
      headers: { 'Content-Type': 'multipart/form-data' },
    })
  },
  colleges: () => request.get('/org/colleges'),
  classes: () => request.get('/org/classes'),
  majors: (collegeId?: number) => request.get('/org/majors', { params: { college_id: collegeId } }),
  teachers: () => request.get('/org/teachers'),
}

export const orgAdminApi = {
  tree: () => request.get('/admin/org/tree'),
  createCollege: (data: { name: string; code?: string }) => request.post('/admin/org/colleges', data),
  updateCollege: (id: number, data: { name: string; code?: string }) => request.put(`/admin/org/colleges/${id}`, data),
  deleteCollege: (id: number) => request.delete(`/admin/org/colleges/${id}`),
  createMajor: (data: { college_id: number; name: string; code?: string }) => request.post('/admin/org/majors', data),
  updateMajor: (id: number, data: { college_id: number; name: string; code?: string }) => request.put(`/admin/org/majors/${id}`, data),
  deleteMajor: (id: number) => request.delete(`/admin/org/majors/${id}`),
  createClass: (data: { major_id: number; name: string; grade?: string }) => request.post('/admin/org/classes', data),
  updateClass: (id: number, data: { major_id: number; name: string; grade?: string }) => request.put(`/admin/org/classes/${id}`, data),
  deleteClass: (id: number) => request.delete(`/admin/org/classes/${id}`),
}

export const operationLogApi = {
  list: (params: Record<string, unknown>, signal?: AbortSignal) => request.get('/admin/operation-logs', { params, signal }),
}

export const uploadApi = {
  /**
   * 上传策略(扩展名白名单 + 单文件上限 + 日配额), 与 /files/upload 的后端校验同源。
   * 前端据此生成 accept 与上传前预校验, 避免 accept 与后端白名单错配。
   */
  policy: () => request.get<unknown, ApiEnvelope<UploadPolicy>>('/files/upload-policy'),
  /**
   * P7-A: 新增可选业务挂载字段 business_type(≤32) / business_id(≥1),
   * 响应带 business_type/business_id/daily_used_bytes;
   * 当日配额用尽返回 40013(与单文件超限 40010 是不同错误, 文案不可合并)。
   */
  file: (file: File, options: { business_type?: string; business_id?: number | string } = {}) => {
    const form = new FormData()
    form.append('file', file)
    if (options.business_type) form.append('business_type', options.business_type.slice(0, 32))
    if (options.business_id !== undefined && options.business_id !== null && options.business_id !== '') {
      form.append('business_id', String(options.business_id))
    }
    return request.post<unknown, ApiEnvelope<UploadResult>>('/files/upload', form, { headers: { 'Content-Type': 'multipart/form-data' } })
  },
}

/**
 * 系统配置(P10): 管理员侧 `/admin/system-configs`。
 *
 * 关于 `has_keys`: 后端在返回配置列表时附带三组 AI 服务的"密钥是否已配置"
 * (`{"llm": bool, "embedding": bool, "rerank": bool}`), 密钥本身只回掩码
 * (`***abcd` 或空串)。两个形状都不加类型泛型 —— 后端正在把返回形态从
 * "纯数组" 调整为 "数组/对象 + has_keys"(与 process 无关的字段变化), 泛型写死
 * 只会让这里变成第二份错误的契约; 归一化统一走 `utils/aiService.ts`
 * 的 `normalizeConfigValues` / `extractHasKeys`。
 */
export const sysConfigApi = {
  /** GET /admin/system-configs: 密钥字段的值是掩码, 不是明文 */
  list: () => request.get('/admin/system-configs'),
  /**
   * PUT /admin/system-configs: 批量更新 `{items: {key: value}}`。
   * 后端 pydantic 限制 items 长度 1..20, 且**未知 key 整体拒绝(40001)** ——
   * 所以调用方只能提交真正变化的字段, 不能把整张表单全量塞进来。
   */
  update: (items: Record<string, string>) => request.put('/admin/system-configs', { items }),
}

/**
 * 健康检查(P10): `/health` 与 `/health/ai`.
 *
 * 这两个端点**直接返回裸对象**(backend/app/main.py), 不走 ResponseUtil 信封,
 * 所以 axios 拦截器不会改写它们, 也**不能**声明成 `ApiEnvelope<T>`(那会撒谎,
 * 并触发 check-api-contract 的"泛型必须 ApiEnvelope"断言的反向错误)。
 * 调用方用 `HealthSnapshot` / `AiHealthSnapshot` 自行断言类型。
 */
export const healthApi = {
  /** 顶层探活: status 可能是 ok / degraded / not_configured */
  status: () => request.get('/health'),
  /** 五段 AI 探针: llm / embedding / rerank / vector_store / ollama */
  ai: () => request.get('/health/ai'),
}

export const academicYearApi = {
  list: () => request.get<unknown, ApiEnvelope<{ active_year: string; years: string[] }>>('/academic-schedule/years'),
}
