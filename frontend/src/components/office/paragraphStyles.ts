// 排版器只读到了以缇为单位的 firstLine。WPS 模板也会用 firstLineChars（百分之一字符）
// 表示首行缩进，两者同时出现时以字符数为准。段落上直接指定的缩进仍优先于样式。
interface ParagraphStyle {
  indent: number
  breakWords: boolean
}

function attr(node: Element | undefined, key = 'val') {
  return node?.getAttributeNS(node.namespaceURI, key)
}

export function wordSetting(xml: Document, name: string) {
  return attr(xml.getElementsByTagNameNS('*', name)[0])
}

export function paragraphStyles(xml: string) {
  const styles = new Map<string, ParagraphStyle>()
  const doc = new DOMParser().parseFromString(xml, 'application/xml')
  for (const style of doc.getElementsByTagNameNS('*', 'style')) {
    if (attr(style, 'type') !== 'paragraph') continue
    const id = attr(style, 'styleId')
    const props = style.getElementsByTagNameNS('*', 'pPr')[0]
    if (!id || !props) continue
    const indent = Number(attr(props.getElementsByTagNameNS('*', 'ind')[0], 'firstLineChars')) / 100
    const wrap = attr(props.getElementsByTagNameNS('*', 'wordWrap')[0])
    if (Number.isFinite(indent) && indent > 0) {
      // 与排版器生成的段落类名一致，避免把文档中的样式名拼进选择器。
      const key = id.replace(/[ .]+/g, '-').replace(/&+/g, 'and').toLowerCase()
      styles.set('docx_' + key, { indent, breakWords: /^(0|false|off)$/.test(wrap || '') })
    }
  }
  return styles
}

// 表格中的项目符号跟随制表符。只把首行标记对齐到下一处默认制表位，不给续行重复留白。
export function applyTableStyle(p: HTMLParagraphElement, style: ParagraphStyle, tabStop: number) {
  const size = parseFloat(getComputedStyle(p.querySelector('span') || p).fontSize)
  if (!p.style.textIndent) p.style.textIndent = size * style.indent + 'px'
  if (style.breakWords && !p.style.wordBreak) p.style.wordBreak = 'break-all'
  const marker = p.style.getPropertyValue('--docx-numbering-marker-content')
  const multiple = Number(p.dataset.docxParagraphGridMultiple)
  const lineHeight = parseFloat(p.style.lineHeight)
  if (!marker.includes('•') || !/(?:\\0{0,5}9\b|\t)/.test(marker) || !p.style.marginInlineStart ||
      !(tabStop > 0 && multiple > 0 && lineHeight > 0) || !p.style.lineHeight.endsWith('pt')) return 0
  const computed = getComputedStyle(p)
  const offset = parseFloat(computed.textIndent) + parseFloat(computed.marginInlineStart)
  const width = Math.ceil((offset + size / 2) / tabStop) * tabStop - offset
  if (!Number.isFinite(width) || width <= 0 || width > p.clientWidth) return 0
  p.dataset.gridMarker = 'true'
  p.style.setProperty('--marker-width', width + 'px')
  p.style.setProperty('--marker-height', lineHeight * Math.ceil(multiple) / multiple + 'pt')
  return width
}
