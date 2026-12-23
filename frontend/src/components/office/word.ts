import {
  awaitRenderedLayout, disposeRenderedDocument, parseAsync, renderDocument, syncNumberingMarkerStyles,
  type Options,
} from '@file-viewer/docx'
import workerUrl from '@file-viewer/docx/worker?url'
import JSZip from 'jszip'
import css from './word.css?inline'
import { restoreShapeStrokes } from './connectors'
import { prepareEastAsianText } from './eastAsian'
import { finishWordLayout, prepareWordLayout } from './layout'
import { prepareTableGrid, prepareTables } from './tables'
import { addStyle, pageViewer, type OpenViewer } from './viewer'
import { prepareWordFonts } from './wordFonts'

// WPS 会将独立页码放在自动调整宽度的居中文本框里。排版器保留了原框宽度，
// 因此只对位于版心正中的单个 PAGE 域补上居中对齐，不改变左右页码或其他页脚。
function alignPageNumbers(root: HTMLElement) {
  for (const field of root.querySelectorAll<HTMLElement>('footer [data-docx-field-instr]')) {
    if (!/^\s*PAGE\b/i.test(field.dataset.docxFieldInstr || '')) continue
    const p = field.closest<HTMLElement>('.docx-shape-textbox > p:only-child')
    const anchor = p?.closest('[data-docx-anchor-horizontal="margin"]')
    const footer = anchor?.closest('footer')
    if (!p || p.style.textAlign || !anchor || !footer || p.textContent.trim() !== field.textContent.trim()) continue
    const box = anchor.getBoundingClientRect(), area = footer.getBoundingClientRect()
    if (Math.abs(box.left + box.right - area.left - area.right) < 2) {
      p.style.textAlign = 'center'
      p.style.position = 'relative'
      p.style.top = Math.max(0, (area.height - parseFloat(getComputedStyle(field).fontSize) * 1.2) / 2) + 'px'
    }
  }
}

export const openViewer: OpenViewer = async (root, file, signal, onPage) => {
  const doc = root.ownerDocument
  addStyle(doc, css)
  signal.addEventListener('abort', () => disposeRenderedDocument(root), { once: true })
  const options: Partial<Options> = {
    workerUrl,
    // 表格按实际边框分页，不能把多出一整像素的行留在上一页。
    paginationTolerance: .5,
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
  await prepareWordFonts(root, signal)
  signal.throwIfAborted()
  syncNumberingMarkerStyles(root)
  // Worker 的布局快照不含部分行高规则、标点压缩设置和箭头端点。仅在需要时读取原件中的对应 XML。
  let zip: JSZip | undefined
  async function readPart(name: string) {
    zip ??= await JSZip.loadAsync(file)
    return zip.file(name)?.async('string')
  }
  await prepareTableGrid(root, readPart, signal)
  await prepareEastAsianText(root, readPart, signal)
  signal.throwIfAborted()
  const finishTables = prepareTables(root)
  prepareWordLayout(root)
  await awaitRenderedLayout(root, options)
  signal.throwIfAborted()
  syncNumberingMarkerStyles(root)
  finishTables()
  finishWordLayout(root)
  alignPageNumbers(root)
  await restoreShapeStrokes(root, readPart, signal)
  signal.throwIfAborted()
  const pages = Array.from(root.querySelectorAll<HTMLElement>('section.docx'))
  if (!pages.length) throw new Error('文档无页面')

  return pageViewer(root, pages, signal, onPage)
}
