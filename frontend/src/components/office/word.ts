import {
  awaitRenderedLayout, disposeRenderedDocument, parseAsync, renderDocument, syncNumberingMarkerStyles,
  type Options,
} from '@file-viewer/docx'
import workerUrl from '@file-viewer/docx/worker?url'
import css from './word.css?inline'
import { restoreConnectors } from './connectors'
import { prepareWordLayout } from './layout'
import { prepareTables } from './tables'
import { addStyle, pageViewer, type OpenViewer } from './viewer'

export const openViewer: OpenViewer = async (root, file, signal, onPage) => {
  const doc = root.ownerDocument
  addStyle(doc, css)
  signal.addEventListener('abort', () => disposeRenderedDocument(root), { once: true })
  const options: Partial<Options> = {
    workerUrl,
    useWorker: true,
    useBase64URL: true,
    strictWordCompatibility: true,
    ignoreLastRenderedPageBreak: false,
    renderAltChunks: false,
    externalResourcePolicy: 'block',
    externalLinkPolicy: 'block',
  }
  const document = await parseAsync(file, options)
  signal.throwIfAborted()
  const nodes: Node[] = await renderDocument(document, options)
  signal.throwIfAborted()
  root.replaceChildren(...nodes)
  // WebKit 的无脚本沙箱不派发图片 load/error。先等待解码，避免分页一直等不到事件。
  await Promise.all(Array.from(root.querySelectorAll('img'), img => img.decode().catch(() => undefined)))
  signal.throwIfAborted()
  syncNumberingMarkerStyles(root)
  const finishTables = prepareTables(root)
  prepareWordLayout(root)
  await awaitRenderedLayout(root, options)
  signal.throwIfAborted()
  syncNumberingMarkerStyles(root)
  finishTables()
  await restoreConnectors(root, file, signal)
  signal.throwIfAborted()
  const pages = Array.from(root.querySelectorAll<HTMLElement>('section.docx'))
  if (!pages.length) throw new Error('文档无页面')

  return pageViewer(root, pages, signal, onPage)
}
