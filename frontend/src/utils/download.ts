/** 触发浏览器 Blob 文件下载，并延迟 1s 释放 ObjectURL，避免 Safari/Firefox 提前撤销导致下载中断。 */
export function downloadBlob(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  document.body.append(link)
  link.click()
  link.remove()
  window.setTimeout(() => URL.revokeObjectURL(url), 1000)
}
