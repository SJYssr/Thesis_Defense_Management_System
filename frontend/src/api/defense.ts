import request from './request'
import type {
  ApiEnvelope,
  ArchiveCandidate,
  ArchiveEligibility,
  ArchiveSubmitPayload,
  PageResult,
  StageTask,
  StageTaskVersion,
} from '@/types/api'

// ---------- 阶段任务(P1) ----------
export const taskApi = {
  list: (params: Record<string, unknown>, signal?: AbortSignal) => request.get<unknown, ApiEnvelope<PageResult<StageTask>>>('/stage-tasks', { params, signal }),
  /**
   * P7-A(D59): POST 的 status 缺省已由 PUBLISHED 改为 DRAFT，
   * 需要直接发布的调用方必须显式传 status: 'PUBLISHED'。
   */
  create: (data: Record<string, unknown>) => request.post<unknown, ApiEnvelope<{ id: number }>>('/stage-tasks', data),
  /** P7-A(D59): PUT 不再接受 status, 状态流转一律走 publish/close */
  update: (id: number, data: Record<string, unknown>) => request.put(`/stage-tasks/${id}`, data),
  /** DRAFT -> PUBLISHED */
  publish: (id: number) => request.post(`/stage-tasks/${id}/publish`),
  /** PUBLISHED -> CLOSED */
  close: (id: number) => request.post(`/stage-tasks/${id}/close`),
  /** P7-A: 该接口已由数组改为分页对象 { items, page, page_size, total } */
  versions: (id: number, params: { page?: number; page_size?: number } = { page: 1, page_size: 20 }) =>
    request.get<unknown, ApiEnvelope<PageResult<StageTaskVersion>>>(`/stage-tasks/${id}/versions`, { params }),
  mine: () => request.get('/stage-tasks/mine'),
  remind: (id: number, content: string) => request.post(`/stage-tasks/${id}/remind`, { content }),
}

// ---------- 答辩排期(P1) ----------
export const defenseApi = {
  adminList: (params: Record<string, unknown>) => request.get('/defense-sessions', { params }),
  create: (data: Record<string, unknown>) => request.post('/defense-sessions', data),
  detail: (id: number) => request.get(`/defense-sessions/${id}`),
  patch: (id: number, data: Record<string, unknown>) => request.patch(`/defense-sessions/${id}`, data),
  validate: (id: number) => request.post(`/defense-sessions/${id}/validate`),
  publish: (id: number, expected_context: string) =>
    request.post(`/defense-sessions/${id}/publish`, null, { params: { expected_context } }),
  // PUBLISHED -> IN_PROGRESS; 非法状态由后端状态机返回 40003(带状态与动作, 直接展示后端 message)
  start: (id: number) => request.post(`/defense-sessions/${id}/start`),
  // PUBLISHED|IN_PROGRESS -> FINISHED; 非法状态返回 40003
  finish: (id: number) => request.post(`/defense-sessions/${id}/finish`),
  cancel: (id: number, reason: string) => request.post(`/defense-sessions/${id}/cancel`, { change_reason: reason }),
  addAssignments: (id: number, cycle_ids: number[], source: 'manual' | 'qualified' | 'handoff' | 'retake' = 'manual') => request.post(`/defense-sessions/${id}/assignments`, { cycle_ids, source }),
  removeAssignment: (sessionId: number, assignmentId: number) =>
    request.delete(`/defense-sessions/${sessionId}/assignments/${assignmentId}`),
  setSeat: (assignmentId: number, data: { seat_status: string; remark?: string }) =>
    request.post(`/defense-assignments/${assignmentId}/seat`, data),
  addExaminer: (id: number, data: { teacher_id: number; examiner_role: string }) =>
    request.post(`/defense-sessions/${id}/examiners`, data),
  removeExaminer: (sessionId: number, examinerId: number) =>
    request.delete(`/defense-sessions/${sessionId}/examiners/${examinerId}`),
  mine: () => request.get('/defense-sessions/mine'),
  retakeCandidates: (params?: { academic_year?: string; stage?: string }) =>
    request.get('/defense-sessions/retake-candidates', { params }),
  eligibilityCheck: (params?: { academic_year?: string; stage?: string; cycle_id?: number }) =>
    request.get('/defense-sessions/eligibility-check', { params }),
  acknowledge: (assignmentId: number, revision: number) => request.post(`/defense-assignments/${assignmentId}/acknowledge`, { revision }),
}

// ---------- 缓/延期答辩二级审批(G4) ----------
export const deferralApi = {
  studentList: () => request.get('/student/defense-deferrals'),
  studentCreate: (data: { stage: string; assignment_id?: number | null; reason: string; attachment_file_id?: number | null }) =>
    request.post('/student/defense-deferrals', data),
  studentCancel: (id: number) => request.post(`/student/defense-deferrals/${id}/cancel`),
  teacherList: (params?: { status?: string }) => request.get('/teacher/defense-deferrals', { params }),
  teacherApprove: (id: number, comment?: string) => request.post(`/teacher/defense-deferrals/${id}/approve`, { comment }),
  teacherReject: (id: number, comment: string) => request.post(`/teacher/defense-deferrals/${id}/reject`, { comment }),
  adminList: (params?: { status?: string; academic_year?: string }) => request.get('/admin/defense-deferrals', { params }),
  adminApprove: (id: number, comment?: string) => request.post(`/admin/defense-deferrals/${id}/approve`, { comment }),
  adminReject: (id: number, comment: string) => request.post(`/admin/defense-deferrals/${id}/reject`, { comment }),
}

// ---------- 评阅与评分(P2) ----------
export const reviewApi = {
  myQueue: () => request.get('/defense-assignments/mine'),
  getReview: (assignmentId: number, signal?: AbortSignal) => request.get(`/defense-assignments/${assignmentId}/review`, { signal }),
  saveDraft: (assignmentId: number, data: { scores: Record<string, number>; comment?: string; expected_draft?: string }) =>
    request.put(`/defense-assignments/${assignmentId}/review`, data),
  submitScore: (assignmentId: number, data: { scores: Record<string, number>; comment?: string; expected_draft?: string }) =>
    request.post(`/defense-assignments/${assignmentId}/scores/submit`, data),
  saveMinutes: (assignmentId: number, qa_minutes: string) =>
    request.put(`/defense-assignments/${assignmentId}/minutes`, { qa_minutes }),
  results: (sessionId?: number) => request.get('/defense-results', { params: sessionId ? { session_id: sessionId } : {} }),
  resultPreview: (assignmentId: number) => request.get(`/defense-assignments/${assignmentId}/result-preview`),
  publishPreview: (assignmentId: number, expected_context: string) =>
    request.post(`/defense-assignments/${assignmentId}/publish-result`, { expected_context }),
  generateResult: (assignmentId: number) => request.post('/defense-results/generate', { assignment_id: assignmentId }),
  // PENDING -> READY; 重复复算返回 40003, 因此按钮只在 result.status === 'PENDING' 时出现
  calculate: (resultId: number) => request.post(`/defense-results/${resultId}/calculate`),
  preview: (resultId: number) => request.get(`/defense-results/${resultId}/preview`),
  publish: (resultId: number) => request.post(`/defense-results/${resultId}/publish`),
  withdraw: (resultId: number, reason: string, expected_context: string) =>
    request.post(`/defense-results/${resultId}/withdraw`, { reason, expected_context }),
  reopen: (scoreId: number, reason: string, expected_context: string) =>
    request.post(`/examiner-scores/${scoreId}/reopen`, { reason, expected_context }),
  exportResultsXlsx: (params?: { academic_year?: string; session_id?: number }) =>
    request.get('/defense-results/export-xlsx', { params, responseType: 'blob' }),
  exportResultDocx: (resultId: number) =>
    request.get(`/defense-results/${resultId}/export-docx`, { responseType: 'blob' }),
}

// ---------- 三方加权评阅(导师评阅 + 交叉盲审评阅人) (G3) ----------
export const evaluationApi = {
  adminList: (academicYear?: string) =>
    request.get('/admin/evaluations', { params: academicYear ? { academic_year: academicYear } : {} }),
  assignPeer: (data: { cycle_ids?: number[]; teacher_id?: number; is_blind?: boolean; academic_year?: string }) =>
    request.post('/admin/evaluations/assign-peer', data),
  teacherList: () => request.get('/teacher/evaluations'),
  teacherSubmit: (id: number, data: { score: number; comment?: string; submit?: boolean }) =>
    request.put(`/teacher/evaluations/${id}`, data),
}

// ---------- 评分表配置(P2) ----------
export const rubricApi = {
  list: (params?: Record<string, unknown>) => request.get('/review-rubrics', { params }),
  create: (data: Record<string, unknown>) => request.post('/review-rubrics', data),
  update: (id: number, data: Record<string, unknown>) => request.put(`/review-rubrics/${id}`, data),
  enable: (id: number) => request.post(`/review-rubrics/${id}/enable`),
}

// ---------- 成果归档(P3) ----------
export const archiveApi = {
  /** GET /archive-packages: P9 起支持可选 status 查询参数(PENDING|ARCHIVED|REVOKED) */
  search: (params: Record<string, unknown>) =>
    request.get<unknown, ApiEnvelope<PageResult<Record<string, unknown>> & { pending_total?: number }>>('/archive-packages', { params }),
  candidates: (params: Record<string, unknown>) =>
    request.get<unknown, ApiEnvelope<PageResult<ArchiveCandidate>>>('/admin/archive-candidates', { params }),
  detail: (id: number) => request.get(`/archive-packages/${id}`),
  /**
   * 管理员一次性提交归档(require_admin, 内部直接 approve → ARCHIVED)。
   * 学生自助入口不要复用本方法, 走 submitStudent() —— 否则学生侧会拿到 40300。
   */
  create: (data: Record<string, unknown>) => request.post('/archive-packages', data),
  /**
   * P9: 学生自助归档资格(require_student)。eligible=false 时 reason 是缺口说明;
   * files 是可以挂进归档包的已上传文件(file_id → sys_file.id)。
   */
  eligibility: (params?: { page?: number; page_size?: number; keyword?: string }) =>
    request.get<unknown, ApiEnvelope<ArchiveEligibility>>('/student/archive/eligibility', { params }),
  /**
   * P9: 学生自助提交归档 → 落 PENDING「待学院确认」, 返回结构与 detail 同形。
   * 落库后状态只能由 state_machine.transition(ARCHIVE, approve|revoke) 推进, 前端不得写 status。
   */
  submitStudent: (data: ArchiveSubmitPayload) =>
    request.post<unknown, ApiEnvelope<Record<string, unknown>>>('/student/archive/packages', data),
  /**
   * P9: 学院确认归档 PENDING → ARCHIVED(require_admin)。
   */
  approve: (id: number, expected_review: number, comment?: string) =>
    request.post<unknown, ApiEnvelope<Record<string, unknown>>>(
      `/archive-packages/${id}/approve`,
      { expected_review, comment },
    ),
  batchApprove: (package_ids: number[], expected_reviews: Record<number, number>, comment?: string) =>
    request.post('/archive-packages/batch-approve', { package_ids, expected_reviews, comment }),
  grantConsent: (id: number, visibility: string) => request.post(`/archive-packages/${id}/consent`, { visibility }),
  revokeConsent: (id: number) => request.delete(`/archive-packages/${id}/consent`),
  returnPackage: (id: number, expected_review: number, comment: string) =>
    request.post(`/archive-packages/${id}/return`, { expected_review, comment }),
  revokePackage: (id: number, expected_review: number) =>
    request.post(`/archive-packages/${id}/revoke`, null, { params: { expected_review } }),
  exportList: () => request.get('/archive-packages/export/list', { responseType: 'blob' }),
  exportZip: (id: number) => request.get(`/archive-packages/${id}/export-zip`, { responseType: 'blob' }),
}

// ---------- 答辩运营统计(P4) ----------
export const statsApi = {
  defenseStats: () => request.get('/dashboard/defense-stats'),
}

// ---------- 优秀毕业论文推优评选与展馆(G5) ----------
export type ExcellenceCandidate = {
  cycle_id: number
  student_name: string
  student_no: string
  topic_title: string
  final_score: number
  plagiarism_rate: number | null
  plagiarism_ok: boolean
  award_level: string | null
  nomination_status: 'NOMINATED' | 'APPROVED' | 'REJECTED' | null
  nomination_status_cn: string
  previous_reason: string | null
  review_comment: string | null
  blocker: string
  version_key: string
}

export const excellenceApi = {
  eligible: (academic_year?: string, page = 1, cycle_id?: number, signal?: AbortSignal) =>
    request.get('/excellence/eligible', { params: { academic_year, page, cycle_id }, signal }),
  nominate: (data: { cycle_id: number; award_level: string; nomination_reason: string; expected_version: string }) =>
    request.post('/excellence/nominate', data),
  adminList: (params: {
    academic_year?: string; status?: string; award_level?: string; record_id?: number; page: number
  }) => request.get('/admin/excellence', { params }),
  adminApprove: (id: number, data: { award_level: string; comment: string; expected_version: string }) =>
    request.post(`/admin/excellence/${id}/approve`, data),
  adminReject: (id: number, comment: string, action: 'reject' | 'revoke', expected_version: string) =>
    request.post(`/admin/excellence/${id}/reject`, { comment, action, expected_version }),
  exportXlsx: (academicYear?: string) =>
    request.get('/admin/excellence/export-xlsx', {
      params: academicYear ? { academic_year: academicYear } : {},
      responseType: 'blob',
    }),
  showcase: (params?: { record_id?: number; academic_year?: string; award_level?: string; keyword?: string; page?: number; page_size?: number }) =>
    request.get('/excellence/showcase', { params }),
  downloadShowcaseFile: (id: number) =>
    request.get(`/excellence/showcase/${id}/file`, { responseType: 'blob' }),
}
