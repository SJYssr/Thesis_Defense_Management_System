export interface ScheduleItem { seq: number; date_range: string; tasks: string }
export interface TaskBookDraft {
  main_tasks: string
  basic_requirements: string
  reference_materials: string
  schedule_items: ScheduleItem[]
}

/** 新任务书自带选题资料和校标模板。已保存的草稿只补空白，编辑过的栏目（含主动清空）始终保留。 */
export function mergeTaskBook(initial: TaskBookDraft, edited: TaskBookDraft, suggested: TaskBookDraft, isNew: boolean) {
  const next = { ...edited }
  let changed = false
  for (const key of ['main_tasks', 'basic_requirements', 'reference_materials'] as const) {
    if (initial[key] !== edited[key] || (!isNew && edited[key].trim())) continue
    if (suggested[key].trim() && suggested[key] !== edited[key]) {
      next[key] = suggested[key]
      changed = true
    }
  }
  // 进度表作为整体处理，避免手动增删或调整周次后错配任务。
  const schedule = JSON.stringify(edited.schedule_items)
  const blank = edited.schedule_items.every(item => !item.date_range.trim() && !item.tasks.trim())
  if ((isNew || blank) && schedule === JSON.stringify(initial.schedule_items)
    && schedule !== JSON.stringify(suggested.schedule_items)) {
    next.schedule_items = suggested.schedule_items
    changed = true
  }
  return changed ? next : null
}
