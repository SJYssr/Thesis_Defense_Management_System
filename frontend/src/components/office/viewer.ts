export interface Viewer {
  count: number
  goTo: (page: number) => void
  zoom: (percent: number) => void
}

export type OpenViewer = (
  container: HTMLElement,
  original: Blob,
  signal: AbortSignal,
  onPage: (page: number) => void,
) => Promise<Viewer>

// 只挂载静态排版结果。文档不能执行脚本、加载站外资源或提交表单。
export const shell = `<!doctype html><html lang="zh-CN"><head>
<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; img-src data: blob:; font-src data: blob:; form-action 'none'; base-uri 'none'">
<style>html,body{margin:0;padding:0;background:#f1f3f2}</style>
</head><body><div id="viewport"><div id="pages"></div></div></body></html>`

export function addStyle(doc: Document, css: string) {
  const style = doc.createElement('style')
  style.textContent = css
  doc.head.append(style)
}
