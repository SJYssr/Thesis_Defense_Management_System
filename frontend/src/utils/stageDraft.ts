export interface DraftDifference {
  key: string
  local: string
  saved: string
}

type Fields = Record<string, string | null | undefined>

/** 三方核对初始值、本页输入与最新草稿。双端同时改一个字段时，把选择留给学生。 */
export function compareDrafts(
  keys: readonly string[], baseline: Fields, local: Fields, saved: Fields, sameDraft: boolean,
) {
  const values: Record<string, string> = {}
  const differences: DraftDifference[] = []
  for (const key of keys) {
    const before = baseline[key] ?? ''
    const mine = local[key] ?? ''
    const latest = saved[key] ?? ''
    const changedHere = mine !== before
    values[key] = sameDraft && changedHere ? mine : latest
    if (changedHere && mine !== latest && (!sameDraft || latest !== before)) {
      differences.push({ key, local: mine, saved: latest })
    }
  }
  return { values, differences }
}
