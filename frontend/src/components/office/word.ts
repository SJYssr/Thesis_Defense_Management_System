import { disposeRenderedDocument, renderAsync } from '@file-viewer/docx'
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
  let finishTables: (() => void) | undefined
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
      if (!signal.aborted && event.phase === 'layout') {
        finishTables = prepareTables(root)
        prepareWordLayout(root)
      }
    },
  })
  signal.throwIfAborted()
  finishTables?.()
  await restoreConnectors(root, file, signal)
  signal.throwIfAborted()
  const pages = Array.from(root.querySelectorAll<HTMLElement>('section.docx'))
  if (!pages.length) throw new Error('文档无页面')

  return pageViewer(root, pages, signal, onPage)
}
