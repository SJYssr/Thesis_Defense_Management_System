import type { UploadPolicy } from '@/types/api'

export function validateReport(file: Pick<File, 'name' | 'size'>, policy: UploadPolicy | null) {
  if (!policy?.stage_report?.length) return '上传规则尚未加载，请重试'
  if (!file.size) return '文件为空，请重新选择'
  const name = file.name.toLowerCase()
  const suffix = name.slice(name.lastIndexOf('.'))
  if (!policy.stage_report.includes(suffix)) return '不支持该格式，请选择 ' + policy.stage_report.join('、') + ' 文件'
  if (file.size > policy.max_upload_size_mb * 1024 * 1024) return '文件超过 ' + policy.max_upload_size_mb + ' MB，请压缩后上传'
  return ''
}

export function formatReportSize(bytes: number) {
  if (bytes < 1024) return bytes + ' B'
  return bytes < 1024 * 1024 ? (bytes / 1024).toFixed(1) + ' KB' : (bytes / 1024 / 1024).toFixed(1) + ' MB'
}
