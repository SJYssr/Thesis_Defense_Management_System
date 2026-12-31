import type { AxiosRequestConfig } from 'axios'
import request from './request'
import type { ApiEnvelope, OverdueScanResult } from '@/types/api'

// ---------- 题目 ----------
export const topicApi = {
  list: (params: Record<string, unknown>, signal?: AbortSignal) => request.get('/topics', { params, signal }),
  detail: (id: number) => request.get(`/topics/${id}`),
  propose: (data: Record<string, unknown>) => request.post('/student/topics/propose', data),
  withdrawProposal: (id: number) => request.post(`/student/topics/${id}/withdraw`),
  myProposals: () => request.get('/student/topics/my-proposals'),
  teacherList: (params: Record<string, unknown>, signal?: AbortSignal) => request.get('/teacher/topics', { params, signal }),
  teacherProposals: (params: Record<string, unknown>, signal?: AbortSignal) => request.get('/teacher/topics/proposals', { params, signal }),
  approveProposal: (id: number, comment?: string) => request.post(`/teacher/topics/${id}/approve-proposal`, { comment }),
  rejectProposal: (id: number, comment: string) => request.post(`/teacher/topics/${id}/reject-proposal`, { comment }),
  create: (data: Record<string, unknown>) => request.post('/teacher/topics', data),
  update: (id: number, data: Record<string, unknown>) => request.put(`/teacher/topics/${id}`, data),
  remove: (id: number) => request.delete(`/teacher/topics/${id}`),
  publish: (id: number) => request.post(`/teacher/topics/${id}/publish`),
  close: (id: number) => request.post(`/teacher/topics/${id}/close`),
  adminList: (params: Record<string, unknown>, signal?: AbortSignal) => request.get('/admin/topics', { params, signal }),
  adminSummary: () => request.get('/admin/topics/summary'),
  adminCreate: (data: Record<string, unknown>) => request.post('/admin/topics', data),
  adminUpdate: (id: number, data: Record<string, unknown>) => request.put(`/admin/topics/${id}`, data),
  adminPublish: (id: number) => request.post(`/admin/topics/${id}/publish`),
  adminBatchPublish: (topic_ids: number[]) => request.post('/admin/topics/batch-publish', { topic_ids }),
  adminRemove: (id: number) => request.delete(`/admin/topics/${id}`),
}

// ---------- 选题 ----------
export const selectionApi = {
  apply: (data: { topic_id: number; reason: string }) => request.post('/student/selections', data),
  mine: () => request.get('/student/selections'),
  cancel: (id: number) => request.post(`/student/selections/${id}/cancel`),
  teacherList: (params: Record<string, unknown>, signal?: AbortSignal) => request.get('/teacher/selections', { params, signal }),
  approve: (id: number, comment?: string) => request.post(`/teacher/selections/${id}/approve`, { comment }),
  reject: (id: number, comment?: string) => request.post(`/teacher/selections/${id}/reject`, { comment }),
  adminList: (params: Record<string, unknown>, signal?: AbortSignal) => request.get('/admin/selections', { params, signal }),
  adminApprove: (id: number, comment?: string) => request.post(`/admin/selections/${id}/approve`, { comment }),
  adminReject: (id: number, comment?: string) => request.post(`/admin/selections/${id}/reject`, { comment }),
  unassignedStudents: (params: Record<string, unknown>, signal?: AbortSignal) => request.get('/admin/selections/unassigned-students', { params, signal }),
  allocate: (data: { student_id: number; topic_id: number; reason?: string }) => request.post('/admin/selections/allocate', data),
}

// ---------- 中途改题 / 换题二级审批 (G2) ----------
export const topicChangeApi = {
  studentList: () => request.get('/student/topic-changes'),
  studentCreate: (data: Record<string, unknown>) => request.post('/student/topic-changes', data),
  studentCancel: (id: number) => request.post(`/student/topic-changes/${id}/cancel`),
  teacherList: (params?: Record<string, unknown>) => request.get('/teacher/topic-changes', { params }),
  teacherApprove: (id: number, comment?: string) => request.post(`/teacher/topic-changes/${id}/approve`, { comment }),
  teacherReject: (id: number, comment: string) => request.post(`/teacher/topic-changes/${id}/reject`, { comment }),
  adminList: (params?: Record<string, unknown>) => request.get('/admin/topic-changes', { params }),
  adminApprove: (id: number, comment?: string) => request.post(`/admin/topic-changes/${id}/approve`, { comment }),
  adminReject: (id: number, comment: string) => request.post(`/admin/topic-changes/${id}/reject`, { comment }),
}

type UploadProgress = (percent: number) => void

function reportBody(file: File, fields: Record<string, number | string>) {
  const body = new FormData()
  for (const [key, value] of Object.entries(fields)) body.append(key, String(value))
  body.append('file', file)
  return body
}

function reportOptions(progress: UploadProgress): AxiosRequestConfig {
  return {
    timeout: 120000,
    onUploadProgress: ({ loaded, total }) => { if (total) progress(Math.round(loaded / total * 100)) },
  }
}

// ---------- 任务书 ----------
export const taskBookApi = {
  teacherList: (params: Record<string, unknown>, signal?: AbortSignal) => request.get('/teacher/task-books', { params, signal }),
  teacherDetail: (cycleId: number) => request.get(`/teacher/task-books/${cycleId}`),
  upload: (cycleId: number, file: File, expected_version: string, progress: UploadProgress) =>
    request.put(`/teacher/task-books/${cycleId}`, reportBody(file, { expected_version }), reportOptions(progress)),
  issue: (cycleId: number, expected_version: string) =>
    request.post(`/teacher/task-books/${cycleId}/issue`, null, { params: { expected_version } }),
  revise: (cycleId: number, expected_version: string) =>
    request.post(`/teacher/task-books/${cycleId}/revise`, null, { params: { expected_version } }),
  studentMine: () => request.get('/student/task-book'),
  acknowledge: (expected_version: string, note?: string) =>
    request.post('/student/task-book/acknowledge', { expected_version, note }),
  exportDocx: (cycleId: number) => request.get(`/task-books/${cycleId}/export-docx`, { responseType: 'blob' }),
}

// ---------- 过程指导记录 / 周报 ----------
export const guidanceApi = {
  weeklyTemplate: () => request.get('/guidance-records/template', { responseType: 'blob' }),
  studentMine: () => request.get('/student/guidance-records'),
  upload: (file: File, expected_cycle_id: number, expected_file_id: number, progress: UploadProgress) =>
    request.post('/student/guidance-records/file', reportBody(file, { expected_cycle_id, expected_file_id }), reportOptions(progress)),
  studentCreate: (data: Record<string, unknown>) => request.post('/student/guidance-records', data),
  teacherList: (params: Record<string, unknown>, signal?: AbortSignal) => request.get('/teacher/guidance-records', { params, signal }),
  teacherStudents: () => request.get('/teacher/guidance-records/students'),
  teacherCreate: (data: Record<string, unknown>) => request.post('/teacher/guidance-records', data),
  teacherConfirm: (id: number, teacher_feedback: string) =>
    request.post(`/teacher/guidance-records/${id}/confirm`, { teacher_feedback }),
  teacherBatchConfirm: (record_ids: number[], teacher_feedback: string) =>
    request.post('/teacher/guidance-records/batch-confirm', { record_ids, teacher_feedback }),
  studentExportDocx: () => request.get('/student/guidance-records/export-docx', { responseType: 'blob' }),
  teacherExportDocx: (cycleId: number) =>
    request.get(`/teacher/guidance-records/${cycleId}/export-docx`, { responseType: 'blob' }),
  adminStats: (params: Record<string, unknown>) => request.get('/admin/guidance-records/stats', { params }),
}

// ---------- 阶段报告(开题/中期/终期 通用) ----------
export interface StageApiConfig {
  studentBase: string
  teacherBase: string
  adminBase: string
}

export const STAGE_API: Record<string, StageApiConfig> = {
  opening: {
    studentBase: '/student/opening-report',
    teacherBase: '/teacher/opening-reports',
    adminBase: '/admin/opening-reports',
  },
  midterm: {
    studentBase: '/student/midterm',
    teacherBase: '/teacher/midterms',
    adminBase: '/admin/midterms',
  },
  final: {
    studentBase: '/student/final-defense',
    teacherBase: '/teacher/final-defenses',
    adminBase: '/admin/final-defenses',
  },
}

/**
 * 阶段审核 decision 三值(P1-A 起 ReviewRequest 显式带 decision，不再靠 comment 是否为空推断):
 * - approve: 通过
 * - request_revision: 退回修改
 * - reject: 直接不通过
 */
export type StageDecision = 'approve' | 'reject' | 'request_revision'

export const stageApi = {
  openingTemplate: () => request.get('/opening-report/template', { responseType: 'blob' }),
  view: (stage: string) => request.get(STAGE_API[stage].studentBase),
  upload: (stage: string, file: File, expected_draft: string, progress: UploadProgress) =>
    request.post(STAGE_API[stage].studentBase, reportBody(file, { expected_draft }), reportOptions(progress)),
  submit: (stage: string, expected: string) =>
    request.post(`${STAGE_API[stage].studentBase}/submit`, undefined, { params: { expected_draft: expected } }),
  withdraw: (stage: string, expected: string) =>
    request.post(`${STAGE_API[stage].studentBase}/withdraw`, undefined, { params: { expected_draft: expected } }),
  versions: (stage: string, signal?: AbortSignal) => request.get(`${STAGE_API[stage].studentBase}/versions`, { signal }),
  draftDiff: (stage: string, expected_draft: string, signal: AbortSignal) =>
    request.get(`${STAGE_API[stage].studentBase}/draft-diff`, { params: { expected_draft }, signal }),
  studentDiff: (stage: string, from_v: number, to_v: number, expected_draft?: string, signal?: AbortSignal) =>
    request.get(`${STAGE_API[stage].studentBase}/diff`, { params: { from_v, to_v, aligned: true, expected_draft }, signal }),
  studentExportDocx: (stage: string) =>
    request.get(`${STAGE_API[stage].studentBase}/export-docx`, { responseType: 'blob' }),
  teacherList: (stage: string, params: Record<string, unknown>, signal?: AbortSignal) => request.get(STAGE_API[stage].teacherBase, { params, signal }),
  teacherDetail: (stage: string, id: number, signal?: AbortSignal) => request.get(`${STAGE_API[stage].teacherBase}/${id}`, { signal }),
  teacherVersions: (stage: string, id: number, signal?: AbortSignal) => request.get(`${STAGE_API[stage].teacherBase}/${id}/versions`, { signal }),
  teacherDiff: (stage: string, id: number, from_v: number, to_v: number, signal?: AbortSignal) =>
    request.get(`${STAGE_API[stage].teacherBase}/${id}/diff`, { params: { from_v, to_v, aligned: true }, signal }),
  teacherExportDocx: (stage: string, id: number) =>
    request.get(`${STAGE_API[stage].teacherBase}/${id}/export-docx`, { responseType: 'blob' }),
  // 注意: score 参数已废弃 —— P1-A 起后端 materials/stages 审核不再写 FinalDefense.score，
  // 正式成绩唯一真源是 DefenseResult.score。提交审核时携带打开页面的版本，防止审批另一版。
  approve: (stage: string, id: number, comment?: string, version?: number) =>
    request.post(`${STAGE_API[stage].teacherBase}/${id}/approve`, {
      comment, expected_version: version,
      decision: 'approve' as StageDecision,
    }),
  reject: (stage: string, id: number, comment?: string, decision: 'reject' | 'request_revision' = 'reject', version?: number) =>
    request.post(`${STAGE_API[stage].teacherBase}/${id}/reject`, { comment, decision, expected_version: version }),
  adminList: (stage: string, params: Record<string, unknown>, signal?: AbortSignal) => request.get(STAGE_API[stage].adminBase, { params, signal }),
  adminDetail: (stage: string, id: number, signal?: AbortSignal) => request.get(`${STAGE_API[stage].adminBase}/${id}`, { signal }),
  adminVersions: (stage: string, id: number, signal?: AbortSignal) => request.get(`${STAGE_API[stage].adminBase}/${id}/versions`, { signal }),
  adminDiff: (stage: string, id: number, from_v: number, to_v: number, signal?: AbortSignal) =>
    request.get(`${STAGE_API[stage].adminBase}/${id}/diff`, { params: { from_v, to_v, aligned: true }, signal }),
  adminExportDocx: (stage: string, id: number) =>
    request.get(`${STAGE_API[stage].adminBase}/${id}/export-docx`, { responseType: 'blob' }),
  adminApprove: (stage: string, id: number, comment?: string, version?: number) =>
    request.post(`${STAGE_API[stage].adminBase}/${id}/approve`, {
      comment, expected_version: version,
      decision: 'approve' as StageDecision,
    }),
  adminReject: (stage: string, id: number, comment?: string, decision: 'reject' | 'request_revision' = 'reject', version?: number) =>
    request.post(`${STAGE_API[stage].adminBase}/${id}/reject`, { comment, decision, expected_version: version }),
}

// ---------- 毕业材料 ----------
export const materialApi = {
  mine: () => request.get('/student/material'),
  studentDiff: (from_file_id: number, to_file_id: number, signal: AbortSignal) =>
    request.get('/student/material/diff', { params: { from_file_id, to_file_id }, signal }),
  teacherDiff: (id: number, from_file_id: number, to_file_id: number, signal: AbortSignal) =>
    request.get(`/teacher/materials/${id}/diff`, { params: { from_file_id, to_file_id }, signal }),
  uploadFile: (file: File, material_type: string, business?: { business_type?: string; business_id?: number }, cycleId?: number) => {
    const form = new FormData()
    form.append('file', file)
    if (business?.business_type) form.append('business_type', business.business_type.slice(0, 32))
    if (business?.business_id) form.append('business_id', String(business.business_id))
    return request.post(`/student/material/files?material_type=${material_type}`, form, {
      params: { expected_cycle_id: cycleId },
      headers: { 'Content-Type': 'multipart/form-data' },
    })
  },
  removeFile: (id: number) => request.delete(`/student/material/files/${id}`),
  savePlagiarism: (data: { plagiarism_rate: number; plagiarism_source?: string }, cycleId?: number) =>
    request.put('/student/material/plagiarism', data, { params: { expected_cycle_id: cycleId } }),
  uploadPlagiarismReport: (file: File, cycleId?: number) => {
    const form = new FormData()
    form.append('file', file)
    return request.post('/student/material/plagiarism-report', form, {
      params: { expected_cycle_id: cycleId },
      headers: { 'Content-Type': 'multipart/form-data' },
    })
  },
  submit: (cycleId: number, expected: string) => request.post('/student/material/submit', undefined, {
    params: { expected_cycle_id: cycleId, expected_submission: expected },
  }),
  withdraw: (expected: string) => request.post('/student/material/withdraw', undefined, { params: { expected_submission: expected } }),
  teacherList: (params: Record<string, unknown>, signal?: AbortSignal) => request.get('/teacher/materials', { params, signal }),
  teacherDetail: (id: number, signal?: AbortSignal) => request.get(`/teacher/materials/${id}`, { signal }),
  approve: (id: number, comment: string | undefined, expected: string) =>
    request.post(`/teacher/materials/${id}/approve`, { comment, expected_submission: expected }),
  reject: (id: number, comment: string | undefined, expected: string, decision: 'reject' | 'request_revision' = 'reject') =>
    request.post(`/teacher/materials/${id}/reject`, { comment, expected_submission: expected, decision }),
  adminList: (params: Record<string, unknown>, signal?: AbortSignal) => request.get('/admin/materials', { params, signal }),
  adminStats: (academicYear?: string) => request.get('/admin/materials/stats', { params: { academic_year: academicYear } }),
  adminFilters: () => request.get('/admin/materials/filters'),
  adminApprove: (id: number, comment: string | undefined, expected: string) =>
    request.post(`/admin/materials/${id}/approve`, { comment, expected_submission: expected }),
  adminReject: (id: number, comment: string | undefined, expected: string, decision: 'reject' | 'request_revision' = 'reject') =>
    request.post(`/admin/materials/${id}/reject`, { comment, expected_submission: expected, decision }),
}

// ---------- 进度 ----------
export const progressApi = {
  mine: () => request.get('/student/progress'),
  teacherStudents: (params: Record<string, unknown>, signal?: AbortSignal) =>
    request.get('/teacher/students/progress', { params, signal }),
  teacherStudentDetail: (id: number) => request.get(`/teacher/students/${id}/progress`),
  sendReminder: (id: number, data: { title: string; content: string; expected_context?: string }) =>
    request.post(`/teacher/students/${id}/reminders`, data),
  adminList: (params: Record<string, unknown>) => request.get('/admin/progress', { params }),
  /** P7-B: 不传 academic_year 时后端按当前学年(academic_year_for)统计, 不再全学年累计 */
  adminSummary: (academicYear?: string) => request.get('/admin/progress/summary', { params: { academic_year: academicYear } }),
  adminRemind: (data: { student_ids: number[]; title: string; content: string }) => request.post('/admin/progress/reminders', data),
  /** P7-B: 逾期扫描; 响应新增 mode(celery|sync)/queued/batches, 入队路径 scanned=0 */
  overdueScan: () => request.post<unknown, ApiEnvelope<OverdueScanResult>>('/admin/progress/overdue-scan'),
  exportXlsx: (params?: Record<string, unknown>) =>
    request.get('/admin/progress/export-xlsx', { params, responseType: 'blob' }),
}
