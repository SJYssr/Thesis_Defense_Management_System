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

export function pageViewer(root: HTMLElement, pages: HTMLElement[], signal: AbortSignal,
  onPage: (page: number) => void): Viewer {
  const doc = root.ownerDocument
  const win = doc.defaultView!
  const viewport = root.parentElement!
  // 先按 Word 纸张的实际宽度排版，缩放和窗口变化只影响显示比例，不能触发重新分页。
  const width = root.offsetWidth
  const height = root.offsetHeight
  const origin = root.getBoundingClientRect().top
  const tops = pages.map(page => page.getBoundingClientRect().top - origin)
  let scale = 1
  let percent = 100
  function resize() {
    const previous = scale
    scale = Math.min(1, doc.documentElement.clientWidth / width) * percent / 100
    if (!scale || !Number.isFinite(scale)) {
      scale = previous
      return
    }
    const y = win.scrollY * scale / previous
    root.style.transform = 'scale(' + scale + ')'
    viewport.style.width = Math.ceil(width * scale) + 'px'
    viewport.style.height = Math.ceil(height * scale) + 'px'
    win.scrollTo(win.scrollX, y)
  }
  function readPosition() {
    if (win.scrollY > 0 && win.scrollY + win.innerHeight >= viewport.offsetHeight - 1) {
      onPage(pages.length)
      return
    }
    const y = (win.scrollY + win.innerHeight / 3) / scale
    const next = tops.findIndex(top => top > y)
    onPage(next === -1 ? pages.length : Math.max(1, next))
  }
  resize()
  win.addEventListener('scroll', readPosition, { passive: true, signal })
  win.addEventListener('resize', resize, { signal })
  return {
    count: pages.length,
    goTo(page) {
      win.scrollTo(0, Math.max(0, (tops[page - 1]! - 12) * scale))
      onPage(page)
    },
    zoom(value) {
      percent = value
      resize()
      readPosition()
    },
  }
}
