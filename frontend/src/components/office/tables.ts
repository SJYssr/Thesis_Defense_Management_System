// WebKit 会在折叠表格边框时把不足一个 CSS 像素的细线舍去。保留原线型和颜色，
// 用完整的边框声明写回（只写 width 会被排版器的 border 简写覆盖）。
function preserveHairlines(root: HTMLElement) {
  const ratio = root.ownerDocument.defaultView?.devicePixelRatio || 1
  // 向上保留两位小数，避免 1⅓px 在 1.5 倍屏幕上被向下截断。
  const width = Math.ceil(100 * Math.ceil(ratio) / ratio) / 100
  const changes: [HTMLElement, string, string][] = []
  for (const cell of root.querySelectorAll<HTMLElement>('article td, article table')) {
    const style = getComputedStyle(cell)
    for (const edge of ['top', 'bottom', 'left', 'right']) {
      const prop = 'border-' + edge
      const size = parseFloat(style.getPropertyValue(prop + '-width'))
      if (!(size > 0)) continue
      const line = style.getPropertyValue(prop + '-style')
      const color = style.getPropertyValue(prop + '-color')
      const original = cell.style.getPropertyValue(prop + '-width') || cell.style.getPropertyValue(prop)
      const pt = /^([\d.]+)pt\b/.exec(original)
      const target = pt ? Number(pt[1]) * 4 / 3 : size
      // 细线向上取整到完整像素时按原宽度保留覆盖率，避免正文表格的网格变粗。
      const painted = size < 1 ? width : size
      const thin = target > 0 && target < 1 && target < painted && line === 'solid' &&
        CSS.supports('color', 'color-mix(in srgb, black 50%, transparent)')
      if (size >= 1 && !thin) continue
      const ink = thin ? 'color-mix(in srgb, ' + color + ' ' + 100 * target / painted + '%, transparent)' : color
      changes.push([cell, prop, painted + 'px ' + line + ' ' + ink])
    }
  }
  for (const [cell, prop, value] of changes) cell.style.setProperty(prop, value)
}

// WPS 中勾选项末尾的全角空格不单独占行。右对齐的日期行也不计算末尾全角空格，保留复制的原文。
function trimWrappedSpace(p: HTMLParagraphElement) {
  const walker = p.ownerDocument.createTreeWalker(p, NodeFilter.SHOW_TEXT)
  let last: Text | undefined
  while (walker.nextNode()) {
    const node = walker.currentNode as Text
    if (node.length) last = node
  }
  if (!last?.data.endsWith('\u3000')) return
  const tail = last.splitText(last.length - 1)
  const span = p.ownerDocument.createElement('span')
  span.style.fontSize = '0'
  tail.before(span)
  span.append(tail)
}

// 显式取消编号后不能再套用列表的首行缩进。表格或段落不能一一对应时沿用原排版。
function restoreListIndents(table: HTMLTableElement, source: Element) {
  const original = source.getElementsByTagNameNS('*', 'p')
  const paragraphs = table.querySelectorAll<HTMLParagraphElement>('td > p')
  if (original.length !== paragraphs.length) return
  paragraphs.forEach((p, i) => {
    if (!p.className || p.style.textIndent) return
    const props = original[i]!.getElementsByTagNameNS('*', 'pPr')[0]
    if (!props || props.getElementsByTagNameNS('*', 'ind').length) return
    const num = props.getElementsByTagNameNS('*', 'numId')[0]
    if (num?.getAttributeNS(num.namespaceURI, 'val') === '0') p.style.textIndent = '0pt'
  })
}

// 排版器把最小行高和固定行高都写成 height。前者还要为单元格内边距留出空间。
function restoreRowHeights(table: HTMLTableElement, source: Element) {
  const rows = Array.from(source.children).filter(el => el.localName === 'tr')
  if (table.rows.length !== rows.length) return
  rows.forEach((sourceRow, i) => {
    const row = table.rows[i]!
    if (!row.style.height.endsWith('pt')) return
    const props = Array.from(sourceRow.children).find(el => el.localName === 'trPr')
    const h = props?.getElementsByTagNameNS('*', 'trHeight')[0]
    if (!h || h.getAttributeNS(h.namespaceURI, 'hRule') !== 'atLeast') return
    const height = Number(h.getAttributeNS(h.namespaceURI, 'val')) / 20
    if (!height || Math.abs(height - parseFloat(row.style.height)) > .01) return
    let padding = 0
    for (const cell of row.cells) {
      const style = getComputedStyle(cell)
      padding = Math.max(padding, parseFloat(style.paddingTop) + parseFloat(style.paddingBottom))
    }
    if (padding > 0) row.style.height = 'calc(' + row.style.height + ' + ' + padding + 'px)'
  })
}

// 固定网格有时写的是自动总宽度。CSS 的 fixed 布局需要确定的表宽，否则会按内容重新分列。
async function restoreFixedGrid(
  root: HTMLElement, readPart: (name: string) => Promise<string | undefined>, signal: AbortSignal,
) {
  const tables = Array.from(root.querySelectorAll<HTMLTableElement>('article > table'))
  const heights = new Set<HTMLTableElement>()
  for (const table of tables) {
    if (table.style.tableLayout !== 'fixed' || table.style.width !== 'auto') continue
    const cols = Array.from(table.querySelectorAll<HTMLTableColElement>(':scope > colgroup > col'))
    if (!cols.length || cols.some(col => !col.style.width.endsWith('pt') || !(parseFloat(col.style.width) > 0))) continue
    table.style.width = cols.reduce((sum, col) => sum + parseFloat(col.style.width) * col.span, 0) + 'pt'
    if (table.querySelector('tr[style*="height:"]')) heights.add(table)
  }
  const grid = root.querySelector('article td > p[class][data-docx-paragraph-grid-multiple]')
  if (!heights.size && !grid) return
  const source = await readPart('word/document.xml')
  signal.throwIfAborted()
  if (!source) return
  const doc = new DOMParser().parseFromString(source, 'application/xml')
  const body = doc.getElementsByTagNameNS('*', 'body')[0]
  if (!body) return
  const originals = Array.from(body.children).filter(el => el.localName === 'tbl')
  if (originals.length !== tables.length) return
  tables.forEach((table, index) => {
    if (grid) restoreListIndents(table, originals[index]!)
    if (heights.has(table)) restoreRowHeights(table, originals[index]!)
  })
}

// 折叠边框会占去部分字宽。按文档指定的列宽与左右内边距校正，避免不同屏幕取整时多挤出一行。
export function alignCellWidth(p: HTMLParagraphElement) {
  const cell = p.parentElement!
  if (cell.localName !== 'td' || !cell.style.width.endsWith('pt') || p.style.width) return
  const cs = getComputedStyle(cell)
  const ps = getComputedStyle(p)
  const start = parseFloat(ps.marginInlineStart)
  const target = parseFloat(cell.style.width) * 4 / 3 - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight)
  const delta = target - start - parseFloat(ps.marginInlineEnd) - p.getBoundingClientRect().width
  if (delta > 0 && delta < 2) p.style.marginInlineStart = start - delta + 'px'
}

// 部分勾选项用带下划线的空格留出填写处。宋体的半字空格以单元格右边界为限。
function fitUnderlinedSpaces(root: HTMLElement) {
  if (!root.dataset.songti) return
  for (const p of root.querySelectorAll<HTMLElement>('td > p[data-docx-paragraph-grid-multiple]')) {
    const blanks = Array.from(p.querySelectorAll<HTMLElement>(':scope > span[style*="text-decoration: underline"]'))
    const first = blanks[0], last = blanks.at(-1)
    if (!first || !last || !p.textContent.trim()) continue
    const tail = last.nextElementSibling
    if (tail && (tail !== p.lastElementChild || tail.textContent !== '\u3000')) continue
    if (blanks.some((span, i) => !/^ +$/.test(span.textContent) || span.style.letterSpacing ||
        !span.style.fontFamily.startsWith('宋体') || (i > 0 && blanks[i - 1]!.nextElementSibling !== span))) continue
    const count = blanks.reduce((sum, span) => sum + span.textContent.length, 0)
    const size = parseFloat(getComputedStyle(first).fontSize)
    const box = p.getBoundingClientRect()
    if (box.height > parseFloat(getComputedStyle(p).lineHeight) * 1.5) continue
    const room = box.right - first.getBoundingClientRect().left
    const width = last.getBoundingClientRect().right - first.getBoundingClientRect().left
    const gap = (Math.min(size * count / 2, room - 1) - width) / count
    if (gap <= 0 || gap > size / 2) continue
    for (const span of blanks) {
      span.style.letterSpacing = gap + (parseFloat(getComputedStyle(span).letterSpacing) || 0) + 'px'
      span.style.textDecorationThickness = '.05em'
    }
    if (p.getBoundingClientRect().height > box.height + 1) {
      for (const span of blanks) span.style.letterSpacing = ''
    }
  }
}

// 自动行距基于文档网格的行高。若原字号已经适合一格，按倍数放大一次即可，
// 避免替代字体的升部和降部触发排版器再次向上取整到两格。
export async function prepareTableGrid(
  root: HTMLElement, readPart: (name: string) => Promise<string | undefined>, signal: AbortSignal,
) {
  await restoreFixedGrid(root, readPart, signal)
  signal.throwIfAborted()
  preserveHairlines(root)
  for (const p of root.querySelectorAll<HTMLParagraphElement>('article > p[style*="line-height:"]')) {
    if (p.style.textAlign === 'right' && p.textContent.endsWith('\u3000') && p.textContent.trim() && !p.querySelector('img,svg,object,canvas,br,math')) trimWrappedSpace(p)
  }
  const lines = new Map<HTMLParagraphElement, number>()
  for (const p of root.querySelectorAll<HTMLParagraphElement>('article td > p[data-docx-paragraph-grid-pitch]')) {
    const pitch = p.dataset.docxParagraphGridPitch
    const multiple = Number(p.dataset.docxParagraphGridMultiple)
    if (!pitch?.endsWith('pt') || !(multiple >= 1 && multiple <= 2) ||
        p.dataset.docxParagraphGridAtLeast !== 'false' || p.querySelector('img,svg,object,canvas,br,math')) continue
    let size = parseFloat(getComputedStyle(p).fontSize)
    for (const run of p.querySelectorAll('[style*="font-size"]')) {
      size = Math.max(size, parseFloat(getComputedStyle(run).fontSize))
    }
    if (size * .75 * 1.2 <= parseFloat(pitch)) lines.set(p, parseFloat(pitch) * multiple)
  }
  for (const [p, height] of lines) {
    delete p.dataset.docxParagraphGridPitch
    p.style.lineHeight = height + 'pt'
    if (!p.textContent && !p.querySelector('[data-docx-field],input') && p.getBoundingClientRect().height * .75 < height) {
      p.style.minHeight = height + 'pt'
    }
  }
  for (const [p, height] of lines) {
    if (p.textContent.endsWith('\u3000') && p.textContent.trim() && p.offsetHeight * .75 > height * 1.5) trimWrappedSpace(p)
  }
  fitUnderlinedSpaces(root)
}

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
    // 表头前可能有 colgroup。在分页完成后一次补齐上框线，避免 WebKit 每移动一行
    // 都重新计算整张表的折叠边框。
    for (const cell of root.querySelectorAll<HTMLElement>('article tr:first-of-type > td[data-split-cell]')) {
      cell.style.borderTop = 'var(--cell-frame-top)'
    }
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
