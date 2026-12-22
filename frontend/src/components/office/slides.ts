import { PptxViewer } from '@file-viewer/pptx'
import workerUrl from '@file-viewer/pptx/worker/pptx.worker.js?url'
import type { OpenViewer } from './viewer'

export const openViewer: OpenViewer = async (root, file, signal, onPage) => {
  // 显式指定样式根，避免跨窗口的 Document 类型判断把样式写到文档根节点。
  const styleRoot = root.attachShadow({ mode: 'open' })
  const target = root.ownerDocument.createElement('div')
  target.style.cssText = 'width: 100vw; height: 100vh; overflow: auto;'
  styleRoot.append(target)
  const buffer = await file.arrayBuffer()
  signal.throwIfAborted()
  const slides = await PptxViewer.open(buffer, target, {
    styleRoot,
    workerUrl,
    signal,
    mode: 'single',
    fitMode: 'contain',
    mediaProcess: false,
    interactive: false,
    externalLinkPolicy: 'block',
    onSlideChange: onPage,
  })
  if (signal.aborted || !slides.slideCount) {
    slides.destroy()
    throw new Error('演示文稿无页面')
  }
  signal.addEventListener('abort', () => slides.destroy(), { once: true })
  return {
    count: slides.slideCount,
    goTo(page) { slides.goToSlide(page) },
    zoom(percent) { return slides.setZoom(percent) },
  }
}
