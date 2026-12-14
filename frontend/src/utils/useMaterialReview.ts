import { onScopeDispose, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { materialApi, type StageDecision } from '@/api/business'
import { currentSessionGeneration } from '@/api/session'
import { useReviewDetail } from './useReviewDetail'

export interface MaterialSubmission { id: number; status: string; submission_key: string }

const outcome = { approve: '已通过', reject: '已驳回', request_revision: '已退回修改' }

function conflict(error: any): boolean {
  return error?.response?.data?.code === 40900
}

/** 审核只操作已看过的提交。冲突时重读详情，新旧评语分开，绝不自动重发。 */
export function useMaterialReview<T extends MaterialSubmission>(
  role: 'teacher' | 'admin',
  read: (id: number, signal: AbortSignal) => Promise<T>,
  refresh: () => Promise<unknown>,
) {
  const { visible, detail, failed, open, retry } = useReviewDetail(read)
  const comment = ref('')
  const previous = ref<string | null>(null)
  const reviewing = ref(false)
  const batching = ref(false)
  const owner = currentSessionGeneration()
  let disposed = false
  onScopeDispose(() => { disposed = true })
  const active = () => !disposed && currentSessionGeneration() === owner

  function openReview(row: { id: number }) {
    if (reviewing.value || batching.value) return
    comment.value = ''
    previous.value = null
    return open(row.id)
  }

  function send(record: MaterialSubmission, decision: StageDecision, text?: string) {
    const { id, submission_key: key } = record
    if (decision === 'approve') {
      return role === 'admin' ? materialApi.adminApprove(id, text, key) : materialApi.approve(id, text, key)
    }
    return role === 'admin' ? materialApi.adminReject(id, text, key, decision) : materialApi.reject(id, text, key, decision)
  }

  async function review(decision: StageDecision) {
    const record = detail.value
    if (reviewing.value || batching.value || !visible.value || record?.status !== 'SUBMITTED' || !active()) return
    if (!record.submission_key) { ElMessage.warning('缺少提交信息，请重新核对材料'); await retry(); return }
    const text = comment.value.trim()
    if (decision !== 'approve' && !text) { ElMessage.warning('请填写需要学生修改的内容'); return }
    reviewing.value = true
    try {
      await send(record, decision, text || undefined)
      if (!active()) return
      ElMessage.success(outcome[decision])
      if (detail.value === record) visible.value = false
    } catch (error) {
      if (!conflict(error) || !active()) return
      if (visible.value && detail.value === record) {
        previous.value = comment.value || previous.value || ''
        comment.value = ''
        await open(record.id)
      }
    } finally {
      reviewing.value = false
    }
    if (active()) await refresh()
  }

  async function batch(selection: MaterialSubmission[], approve: boolean) {
    if (batching.value || reviewing.value || visible.value || !active()) return
    const pending = selection.filter(r => r.status === 'SUBMITTED')
      .map(({ id, status, submission_key }) => ({ id, status, submission_key }))
    if (!pending.length) { ElMessage.warning('请先勾选待审核的材料'); return }
    const action = approve ? '通过' : '驳回'
    let text: string | undefined
    batching.value = true
    try {
      try {
        if (!approve) {
          const { value } = await ElMessageBox.prompt(
            `将为 ${pending.length} 份材料统一填写驳回意见`, '批量驳回',
            { inputPlaceholder: '请输入驳回意见', inputValidator: (v: string) =>
              !!v?.trim() && v.trim().length <= 500 || '请填写 1 到 500 字的驳回意见' },
          )
          text = value.trim()
        }
        if (!active()) return
        await ElMessageBox.confirm(`确认${action}选中的 ${pending.length} 份待审核材料？`, `批量${action}`, { type: 'warning' })
      } catch { return }

      let succeeded = 0
      let changed = 0
      // 限制在途请求，单条冲突不阻断其他已确认的材料。
      for (let i = 0; i < pending.length && active(); i += 4) {
        const results = await Promise.allSettled(pending.slice(i, i + 4).map(async row => {
          if (!row.submission_key) { changed++; return }
          await send(row, approve ? 'approve' : 'reject', text)
          succeeded++
        }))
        changed += results.filter(r => r.status === 'rejected' && conflict(r.reason)).length
      }
      if (!active()) return
      const failed = pending.length - succeeded - changed
      ElMessage[succeeded === pending.length ? 'success' : 'warning'](
        `已${action} ${succeeded}/${pending.length} 份材料`
        + (changed ? `，${changed} 份已更新，请重新核对` : '')
        + (failed ? `，${failed} 份未确认成功，请核对处理结果` : ''),
      )
      await refresh()
    } finally {
      batching.value = false
    }
  }

  return { visible, detail, failed, openReview, retry, comment, previous, reviewing, review, batching, batch }
}
