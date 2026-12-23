// Word 对中西文混排的两端对齐段落会压缩字间距。仅在短英文词被连字符拆开时
// 尝试小幅收紧，若仍无法排在同一行就保持原设置。保留原字符，复制时不引入特殊符号。
function fitHyphenatedWords(p: HTMLParagraphElement, lineHeight: number) {
  if (p.style.letterSpacing || p.style.textAlign !== 'justify' || !/\w-\w/.test(p.textContent) ||
      !/\p{Script=Han}/u.test(p.textContent)) return
  const doc = p.ownerDocument
  const walker = doc.createTreeWalker(p, NodeFilter.SHOW_TEXT)
  const words: Range[] = []
  for (let node = walker.nextNode() as Text | null; node; node = walker.nextNode() as Text | null) {
    for (const match of node.data.matchAll(/\b[A-Za-z0-9]{1,20}-[A-Za-z0-9]{1,20}\b/g)) {
      const word = doc.createRange()
      word.setStart(node, match.index)
      word.setEnd(node, match.index + match[0].length)
      words.push(word)
    }
  }
  const wraps = (word: Range) => word.getBoundingClientRect().height > lineHeight * 1.4
  const broken = words.filter(wraps)
  if (!broken.length) return
  for (const spacing of ['-.01em', '-.02em']) {
    p.style.letterSpacing = spacing
    if (broken.some(wraps)) continue
    for (const word of words.reverse()) {
      if (!wraps(word)) continue
      const span = doc.createElement('span')
      span.style.whiteSpace = 'pre'
      word.surroundContents(span)
    }
    return
  }
  p.style.letterSpacing = ''
}

// Word 允许段落跨页。将可拆的正文段落按实际行框切开，让排版器在行间分页。
// Range 保留每个 run 的字体、链接和上下标，带图形、域或手动分页的段落由排版器处理。
function allowLineBreaks(p: HTMLParagraphElement) {
  if (p.dataset.docxKeepLines || p.dataset.docxKeepNext || !p.textContent?.trim() ||
      p.querySelector('br,svg,img,object,math,canvas,[data-docx-tab],input,[data-docx-field]')) return
  const lineHeight = parseFloat(getComputedStyle(p).lineHeight)
  if (!Number.isFinite(lineHeight) || lineHeight < 3) return
  fitHyphenatedWords(p, lineHeight)
  const lines = Math.round(p.getBoundingClientRect().height / lineHeight)
  const minimum = p.dataset.docxWidowControl ? 2 : 1
  if (lines < 2 * minimum || lines > 500) return

  const doc = p.ownerDocument
  const walker = doc.createTreeWalker(p, NodeFilter.SHOW_TEXT)
  const range = doc.createRange()
  const breaks: [Text, number][] = []
  let top: number | undefined
  let nextLine = minimum
  // 每段文字先检测末字是否跨行，跨行时二分查找首字，避免逐字测量。
  for (let node = walker.nextNode() as Text | null; node && nextLine <= lines - minimum;
    node = walker.nextNode() as Text | null) {
    if (!node.length) continue
    const part = node
    const center = (index: number) => {
      range.setStart(part, index)
      range.setEnd(part, index + 1)
      const rect = range.getBoundingClientRect()
      return rect.top + rect.height / 2
    }
    top ??= center(0)
    const last = center(node.length - 1)
    let start = 0
    while (start < node.length && nextLine <= lines - minimum) {
      const boundary = top + lineHeight * (nextLine - .5)
      if (last < boundary) break
      let left = start
      let right = node.length - 1
      while (left < right) {
        const mid = Math.floor((left + right) / 2)
        if (center(mid) < boundary) left = mid + 1
        else right = mid
      }
      breaks.push([node, left])
      start = left + 1
      nextLine++
    }
  }
  const justify = getComputedStyle(p).textAlign === 'justify'
  for (const point of breaks.reverse()) {
    range.setStart(...point)
    range.setEnd(p, p.childNodes.length)
    const rest = p.cloneNode(false) as HTMLParagraphElement
    rest.removeAttribute('id')
    rest.dataset.docxContinued = 'true'
    rest.removeAttribute('data-docx-page-break-before')
    rest.append(range.extractContents())
    Object.assign(rest.style, { textIndent: '0', marginTop: '0', minHeight: '0', breakBefore: 'auto' })
    p.after(rest)
    p.style.marginBottom = '0'
    if (justify) p.style.textAlignLast = 'justify'
  }
}

// 学校模板常把一整节装进同一个表格单元格。仅拆跨页的单格段落，保留外框和合并列。
function allowRowBreaks(row: HTMLTableRowElement, height: number) {
  const cell = row.cells[0]
  if (row.cells.length !== 1 || !cell || cell.rowSpan !== 1 || cell.childElementCount < 2) return
  const rowHeight = row.getBoundingClientRect().height
  if (rowHeight < height * .9 || (row.style.breakInside === 'avoid' && rowHeight <= height)) return
  if (cell.querySelector(':scope > :not(p)')) return
  // 先拆长段，避免表格在页尾因放不下整段而空掉半页。
  cell.querySelectorAll<HTMLParagraphElement>(':scope > p').forEach(allowLineBreaks)
  // 拆出的行之间没有横线。每次分页后，只在各页的首尾行绘制原单元格的外框。
  const style = getComputedStyle(cell)
  cell.style.setProperty('--cell-frame-top', cell.style.borderTop || style.borderTop)
  cell.style.setProperty('--cell-frame-bottom', cell.style.borderBottom || style.borderBottom)
  cell.dataset.splitCell = 'true'
  const parts = Array.from(cell.children)
  const rows = row.ownerDocument.createDocumentFragment()
  for (const [index, part] of parts.entries()) {
    const tr = row.cloneNode(false) as HTMLTableRowElement
    const td = cell.cloneNode(false) as HTMLTableCellElement
    tr.style.height = 'auto'
    if (index) Object.assign(td.style, { borderTop: 'none', paddingTop: '0' })
    if (index < parts.length - 1) Object.assign(td.style, { borderBottom: 'none', paddingBottom: '0' })
    td.append(part)
    tr.append(td)
    rows.append(tr)
  }
  row.replaceWith(rows)
}

export function prepareWordLayout(root: HTMLElement) {
  for (const page of root.querySelectorAll('section.docx')) {
    const layout = getComputedStyle(page)
    const height = parseFloat(layout.minHeight) - parseFloat(layout.paddingTop) - parseFloat(layout.paddingBottom)
    const paragraphs = page.querySelectorAll<HTMLParagraphElement>('article > p')
    // 居中表格比正文区宽时，浏览器会把 auto 外边距归零。以版心为准向两侧等量伸出。
    for (const table of page.querySelectorAll<HTMLTableElement>('article > table')) {
      const style = table.style
      if (style.marginLeft === 'auto' && style.marginRight === 'auto' && style.width.endsWith('pt')) {
        style.marginLeft = 'calc((100% - ' + style.width + ') / 2)'
      }
    }
    for (const p of paragraphs) {
      const size = p.querySelector<HTMLElement>(':scope > span:first-child')?.style.fontSize
      if (size && p.style.lineHeight.endsWith('pt') && !p.querySelector('svg,img,math')) p.style.fontSize = size
    }
    paragraphs.forEach(allowLineBreaks)
    if (height > 0) {
      for (const row of page.querySelectorAll<HTMLTableRowElement>('article > table tr')) allowRowBreaks(row, height)
    }
  }
}

// 分页器把相邻段落的间距合并到了后一个段落。跨页后不能把上一页的段后距带到页首。
export function finishWordLayout(root: HTMLElement) {
  let prior: HTMLElement | null = null
  const leading: HTMLElement[] = []
  for (const article of root.querySelectorAll('section.docx > article')) {
    const first = article.querySelector<HTMLElement>(':scope > p:first-child')
    if (prior && first && !first.dataset.docxPageBreakBefore) {
      const before = parseFloat(first.style.getPropertyValue('--docx-spacing-before-points'))
      const after = parseFloat(prior.style.getPropertyValue('--docx-spacing-after-points'))
      if (before === 0 && after > 0 && first.style.marginTop.endsWith('pt') && parseFloat(first.style.marginTop) === after) {
        first.style.marginTop = '0'
      }
    }
    prior = article.querySelector<HTMLElement>(':scope > p:last-child')
    // 参考文献的中西文分隔如果刚好落在悬挂缩进的续行行首，不应再计一次缩进。
    for (const p of article.querySelectorAll<HTMLElement>(':scope > p[style*="--docx-hanging-indent"]')) {
      const left = p.getBoundingClientRect().left
      for (const span of p.querySelectorAll<HTMLElement>('span[data-word-spacing]')) {
        const gap = parseFloat(span.style.marginLeft)
        if (gap > 0 && Math.abs(span.getBoundingClientRect().left - left - gap) < .5) leading.push(span)
      }
    }
  }
  for (const span of leading) span.style.marginLeft = '0'
}
