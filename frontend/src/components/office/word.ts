import { disposeRenderedDocument, renderAsync } from '@file-viewer/docx'
import workerUrl from '@file-viewer/docx/worker?url'
import css from './word.css?inline'
import { restoreConnectors } from './connectors'
import { prepareWordLayout } from './layout'
import { addStyle, pageViewer, type OpenViewer } from './viewer'

export const openViewer: OpenViewer = async (root, file, signal, onPage) => {
  const doc = root.ownerDocument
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

  return pageViewer(root, pages, signal, onPage)
}
