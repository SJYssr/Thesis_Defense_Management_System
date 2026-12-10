/**
 * 全局时间格式化工具（单源）。
 * 约定：所有面向用户展示的时间最小精度为秒（YYYY-MM-DD HH:mm:ss），绝不展示毫秒/微秒。
 */
const ISO_FRACTIONAL_RE = /^(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2}:\d{2})(?:\.\d+)?(?:[Zz]|[+-]\d{2}:?\d{2})?$/

export function formatDateTime(value?: string | null, fallback = '—'): string {
  const raw = String(value ?? '').trim()
  if (!raw) return fallback
  const m = ISO_FRACTIONAL_RE.exec(raw)
  if (m) return `${m[1]} ${m[2]}`
  return raw.replace('T', ' ').replace(/\.\d+(?:[Zz]|[+-]\d{2}:?\d{2})?$/, '').slice(0, 19)
}

export function formatDateMinute(value?: string | null, fallback = '—'): string {
  const full = formatDateTime(value, '')
  return full ? full.slice(0, 16) : fallback
}

export function formatDate(value?: string | null, fallback = '—'): string {
  const full = formatDateTime(value, '')
  return full ? full.slice(0, 10) : fallback
}
