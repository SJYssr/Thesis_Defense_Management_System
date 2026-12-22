import { disposeRenderedDocument, renderAsync } from '@file-viewer/docx'
import workerUrl from '@file-viewer/docx/worker?url'
import css from './word.css?inline'
import { restoreConnectors } from './connectors'
import { prepareWordLayout } from './layout'
import { addStyle, type OpenViewer } from './viewer'

export const openViewer: OpenViewer = async (root, file, signal, onPage) => {
  const doc = root.ownerDocument
  const win = doc.defaultView!
  const viewport = root.parentElement!
  addStyle(doc, css)
  signal.addEventListener('abort', () => disposeRenderedDocument(root), { once: true })
  await renderAsync(file, root, undefined, {
    workerUrl,
    useWorker: true,
    useBase64URL: true,
    awaitLayout: true,
    strictWordCompatibility: true,
    ignoreLastRenderedPageBreak: false,
    renderAltChunks: false,
    externalResourcePolicy: 'block',
    externalLinkPolicy: 'block',
    progress(event) {
      if (!signal.aborted && event.phase === 'layout') prepareWordLayout(root)
    },
  })
  signal.throwIfAborted()
  await restoreConnectors(root, file, signal)
  signal.throwIfAborted()
  const pages = Array.from(root.querySelectorAll<HTMLElement>('section.docx'))
  if (!pages.length) throw new Error('文档无页面')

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
