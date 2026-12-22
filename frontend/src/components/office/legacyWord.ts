import { mountMsDoc, MsDocWorkerClient } from '@file-viewer/doc'
import DocWorker from '@file-viewer/doc/worker?worker'
import css from './word.css?inline'
import { addStyle, pageViewer, type OpenViewer } from './viewer'

// 旧版二进制 Word 常常只有部分页面信息，按文档提供的宽度连续阅读。
export const openViewer: OpenViewer = async (root, file, signal, onPage) => {
  const bytes = await file.arrayBuffer()
  signal.throwIfAborted()
  const worker = new MsDocWorkerClient(new DocWorker())
  const lifetime = AbortSignal.any([signal, AbortSignal.timeout(60000)])
  const interrupted = new Promise<never>((_, reject) => {
    lifetime.addEventListener('abort', () => reject(lifetime.reason), { once: true })
  })
  try {
    const parse = worker.parseToHtml(bytes, {
      parseOptions: { includePageGeometry: true },
      renderOptions: { reviewMode: 'final', externalLinkPolicy: 'block', externalResourcePolicy: 'block' },
    })
    const result = await Promise.race([parse, interrupted])
    signal.throwIfAborted()
    if (!result.html || result.meta.fib.fEncrypted) throw new Error('无法读取 Word 原件')
    addStyle(root.ownerDocument, css)
    mountMsDoc(root, result)
    const page = root.querySelector<HTMLElement>('.msdoc-root')!
    const section = result.parsed.pageSections?.[0]?.section
    const pageWidth = result.layoutPages?.[0]?.width || (section?.pageWidthTwips || 0) / 15
    page.style.width = pageWidth > 0 ? pageWidth + 'px' : '210mm'
    page.style.margin = '12px'
    if (!result.layoutPages?.length) {
      const margins = section?.marginsTwips
      page.style.padding = [margins?.top, margins?.right, margins?.bottom, margins?.left]
        .map(value => value == null ? '20mm' : Math.max(0, value / 15) + 'px').join(' ')
    }
    await Promise.all(Array.from(page.querySelectorAll('img'), image => image.decode().catch(() => undefined)))
    signal.throwIfAborted()
    return pageViewer(root, [page], signal, onPage)
  } finally {
    worker.destroy()
  }
}
