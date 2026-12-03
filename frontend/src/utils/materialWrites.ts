import { currentSessionGeneration } from '@/api/session'

// 页面卸载后已发出的保存、提交或上传仍会完成。重新打开同一材料时应先等此次写入结束。
const pending = new Map<string, Promise<void>>()

export function materialWriteScope(resource: string) {
  const key = `${currentSessionGeneration()}:${resource}`
  function runWrite(write: () => Promise<void>) {
    const active = pending.get(key)
    if (active) return active
    const work = write().finally(() => pending.delete(key))
    pending.set(key, work)
    return work
  }
  return { runWrite, previousWrite: pending.get(key) }
}
