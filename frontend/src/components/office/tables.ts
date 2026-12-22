// 分页器会清掉纯空白的续页。表格里的空白行可以是签字区，末尾段落也占行高。
// 隐藏的换行标记只参与内容判定，不增加文字或布局高度。
function preserveBlankRows(root: HTMLElement) {
  for (const part of root.querySelectorAll('article > table tr, article > table + p:last-child')) {
    if (part.textContent.trim() || part.querySelector('br, img, svg, canvas, math, table')) continue
    const paragraph = part.matches('p') ? part : part.querySelector('td > p')
    if (!paragraph) continue
    const marker = root.ownerDocument.createElement('br')
    marker.hidden = true
    paragraph.append(marker)
  }
}

// 中文短句在 Word 表格内允许略微收紧标点附近的间距。只处理使用同一字体、
// 末尾标点被挤到第二行的短句。无法省下一行时还原字距。
function fitTableLines(root: HTMLElement) {
  const candidates = new Map<HTMLElement, number>()
  for (const span of root.querySelectorAll<HTMLElement>('article > table td > p > span:only-child')) {
    if (span.style.letterSpacing || span.childElementCount || !/[。；，、：！]$/u.test(span.textContent) ||
        !/\p{Script=Han}/u.test(span.textContent) || span.closest('tr')?.cells.length === 1) continue
    const p = span.parentElement!
    const line = parseFloat(getComputedStyle(p).lineHeight)
    if (!Number.isFinite(line) || line <= 0 || Math.abs(p.offsetHeight - 2 * line) > 1) continue
    candidates.set(span, line)
  }
  for (const spacing of ['-.015em', '-.025em']) {
    for (const span of candidates.keys()) span.style.letterSpacing = spacing
    for (const [span, line] of candidates) {
      if (span.parentElement!.offsetHeight < line * 1.5) candidates.delete(span)
    }
  }
  for (const span of candidates.keys()) span.style.letterSpacing = ''
}

// 一字一行的窄列标题可能纵向合并了多行。分页前只为首行预留高度，
// 分页后把其余文字放回对应的续表单元格。未跨页的标题保留原有居中方式。
export function prepareTables(root: HTMLElement) {
  preserveBlankRows(root)
  fitTableLines(root)
  const labels: { paragraph: HTMLElement; chars: string[]; line: number; cells: HTMLTableCellElement[] }[] = []
  for (const cell of root.querySelectorAll<HTMLTableCellElement>('article > table td[rowspan]')) {
    const p = cell.querySelector<HTMLElement>(':scope > p:only-child')
    if (!p || cell.rowSpan <= 1 || cell.closest('tr')?.dataset.docxRepeatHeader || p.style.height || p.childNodes.length !== 1 ||
        p.firstElementChild?.localName !== 'span' || p.firstElementChild.childElementCount) continue
    if (!/^\p{Script=Han}{2,30}$/u.test(p.textContent)) continue
    const chars = Array.from(p.textContent)
    const line = parseFloat(getComputedStyle(p).lineHeight)
    if (!Number.isFinite(line) || line <= 0 || Math.abs(p.offsetHeight - chars.length * line) > 1 ||
        cell.offsetHeight < 2 * p.offsetHeight) continue
    cell.dataset.mergedLabel = String(labels.length)
    labels.push({ paragraph: p, chars, line, cells: [] })
  }
  for (const { paragraph, line } of labels) paragraph.style.height = line + 'px'
  return () => {
    if (!labels.length) return
    // 分页器会把合并格的属性复制给每页的续格，一次遍历即可按原格分组。
    for (const cell of root.querySelectorAll<HTMLTableCellElement>('td[data-merged-label]')) {
      labels[Number(cell.dataset.mergedLabel)]?.cells.push(cell)
    }
    for (const { paragraph, chars, line, cells } of labels) {
      // 恢复段落高度前测量各页可用空间，否则第一段会把所在行重新撑开。
      const capacities = Array.from(cells, cell => {
        const style = getComputedStyle(cell)
        const room = cell.clientHeight - parseFloat(style.paddingTop) - parseFloat(style.paddingBottom)
        return Math.max(1, Math.floor((room + .5) / line))
      })
      paragraph.style.height = ''
      if (cells.length < 2) continue
      let offset = 0
      for (const [index, cell] of cells.entries()) {
        if (offset >= chars.length) break
        const count = index === cells.length - 1 ? chars.length : capacities[index]!
        const block = index === 0 ? paragraph : paragraph.cloneNode(true) as HTMLElement
        block.firstElementChild!.textContent = chars.slice(offset, offset + count).join('')
        if (index > 0) {
          block.removeAttribute('id')
          block.firstElementChild!.removeAttribute('id')
          cell.style.verticalAlign = 'top'
          cell.append(block)
        }
        offset += count
      }
    }
  }
}
