/** Excel 打开 CSV 时保留字段边界，避免将用户输入当作公式。 */
export function csvCell(value: unknown): string {
  const text = String(value ?? '')
  const escaped = typeof value === 'string' && /^\s*[=+@-]/.test(text) ? "'" + text : text
  return '"' + escaped.replaceAll('"', '""') + '"'
}
