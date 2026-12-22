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
  // 文件中的表单域也只展示原值。保留正文选择和复制，不禁用整个阅读区。
  for (const field of root.querySelectorAll('input, textarea, select, button')) field.setAttribute('disabled', '')
  for (const field of root.querySelectorAll('[contenteditable]')) field.setAttribute('contenteditable', 'false')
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
  let positionObserver: IntersectionObserver | undefined
  let observedHeight = 0
  // 沙箱不允许执行脚本。在 WebKit 中，子窗口的 scroll/resize 监听器也不会收到事件。
  // 从宿主页观察阅读位置处的一条水平线，滚轮、触控和拖动滚动条共用同一个页码。
  function observePosition(height: number) {
    if (pages.length < 2 || height <= 0 || observedHeight === height) return
    observedHeight = height
    positionObserver?.disconnect()
    const line = Math.floor(height / 3)
    positionObserver = new IntersectionObserver(readPosition, {
      root: doc,
      rootMargin: `-${line}px 0px -${height - line - 1}px 0px`,
    })
    for (const page of pages) positionObserver.observe(page)
  }
  function resize() {
    if (signal.aborted) return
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
    observePosition(doc.documentElement.clientHeight)
    readPosition()
  }
  function readPosition() {
    if (signal.aborted) return
    const visible = doc.documentElement.clientHeight
    if (win.scrollY > 0 && win.scrollY + visible >= viewport.offsetHeight - 1) {
      onPage(pages.length)
      return
    }
    const y = (Math.max(0, win.scrollY) + Math.floor(visible / 3) + 1) / scale
    const next = tops.findIndex(top => top > y)
    onPage(next === -1 ? pages.length : Math.max(1, next))
  }
  resize()
  const sizeObserver = new ResizeObserver(resize)
  if (win.frameElement) sizeObserver.observe(win.frameElement)
  win.addEventListener('scroll', readPosition, { passive: true, signal })
  signal.addEventListener('abort', () => {
    sizeObserver.disconnect()
    positionObserver?.disconnect()
  }, { once: true })
  return {
    count: pages.length,
    goTo(page) {
      win.scrollTo(0, Math.max(0, (tops[page - 1]! - 12) * scale))
      onPage(page)
    },
    zoom(value) {
      percent = value
      resize()
    },
  }
}
