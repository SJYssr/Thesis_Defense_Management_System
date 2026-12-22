import { applyTableStyle, paragraphStyles, wordSetting } from './paragraphStyles'

// DOCX 的 compressPunctuation 会在必要时压缩标点，浏览器默认的禁则处理会把前一个汉字也推到下一行。
// 只调整排版，保留每个 run 中的原字符、上下标和链接。仍由浏览器量行、分页。
const han = /\p{Script=Han}/u
const punctuation = /[，。、；：（）！？《》“”]/
const nonText = 'svg,img,object,math,canvas,br,input,[data-docx-field],.docx-text-scale'

interface Glyph {
  node: Text
  offset: number
  char: string
  advance: number
  gap: number
  squeeze: number
  keep?: number
  trailing?: boolean
}

// 部分宋体替代字体采用比例数字和窄引号。表格使用等宽数字时按原字号补足空白。
function tableSpacing(char: string, size: number, width: number) {
  if (/[“”‘’]/.test(char)) return size - width
  if (/\d/.test(char)) return size / 2 - width
  if (/[.,:;]/.test(char)) return Math.max(0, size / 4 - width)
  return 0
}

function readGlyphs(p: HTMLParagraphElement, ctx: CanvasRenderingContext2D, table: boolean) {
  const glyphs: Glyph[] = []
  const walker = p.ownerDocument.createTreeWalker(p, NodeFilter.SHOW_TEXT)
  const style = getComputedStyle(p)
  const words = style.getPropertyValue('--docx-auto-space-de').trim() !== 'false'
  const numbers = style.getPropertyValue('--docx-auto-space-dn').trim() !== 'false'
  const western = (char: string) => (words && /[A-Za-z ]/.test(char)) || (numbers && /\d/.test(char))
  let previous = ''
  let em = 0
  for (let node = walker.nextNode() as Text | null; node; node = walker.nextNode() as Text | null) {
    if (!node.length || node.parentElement!.closest('[data-docx-tab]')) continue
    const run = getComputedStyle(node.parentElement!)
    if (parseFloat(run.letterSpacing) || run.display === 'none') return
    const size = parseFloat(run.fontSize)
    ctx.font = [run.fontStyle, run.fontWeight, run.fontSize, run.fontFamily].join(' ')
    const song = table && /^["']?宋体/.test(run.fontFamily)
    em = Math.max(em, size)
    for (let offset = 0; offset < node.length; offset++) {
      const char = node.data[offset]!
      const boundary = (han.test(char) && western(previous)) || (western(char) && han.test(previous))
      const width = char.charCodeAt(0) < 0x2e80 ? ctx.measureText(char).width : size
      const gap = (boundary ? size / 4 : 0) + (song ? tableSpacing(char, size, width) : 0)
      const advance = width + gap
      glyphs.push({ node, offset, char, advance, gap, squeeze: 0 })
      previous = char
    }
  }
  return { glyphs, em, indent: parseFloat(style.textIndent) || 0 }
}

// 先按英文单词、引文编号和单个汉字试排。每次只压缩本行所需的宽度，单个标点最多让出半字。
function fitLines(text: string, glyphs: Glyph[], em: number, width: number, indent: number,
                  breakWords: boolean, legacyBreaks: boolean) {
  const tokens = Array.from(text.matchAll(breakWords ? /./gu : /\[\d+\]|[A-Za-z0-9]+(?:[.-][A-Za-z0-9]+)*|./gu))
  for (const token of tokens) {
    const first = glyphs[token.index]!
    const last = glyphs[token.index + token[0].length - 1]!
    // 数字可能另有字距修正。此时不再用一个跨越这些节点的容器包住整个单词。
    if (token[0].includes('-') && first.node === last.node && token[0].length * em < width &&
        !glyphs.slice(token.index + 1, token.index + token[0].length).some(g => g.gap)) {
      first.keep = token[0].length
    }
  }
  let current = 0
  while (current < tokens.length) {
    const start = tokens[current]!.index
    const room = width - (start === 0 ? indent : 0)
    let advance = 0, capacity = 0, pairs = 0
    let overflow = 0, fit = current
    for (let k = current; k < tokens.length; k++) {
      const token = tokens[k]!
      const next = token.index + token[0].length
      for (let j = token.index; j < next; j++) {
        const glyph = glyphs[j]!
        advance += glyph.advance
        if (punctuation.test(glyph.char)) capacity += em / 2
        if (j > start) {
          const prev = text[j - 1]!
          if ((/[），。、；》]/.test(prev) || (breakWords && prev === '”')) &&
              (/[，、。；：（]/.test(glyph.char) || (breakWords && glyph.char === '“'))) pairs += em / 2
        }
      }
      if (advance > room + 3 * em) break
      if (/[“‘《（【(]$/.test(token[0]) || /[，。；：、！？）》】”’),.:;!?]/.test(text[next] || '')) continue
      // 行尾句读、相邻标点和不可拆的连字符单词可以用到更多的标点留白。
      const closingQuote = breakWords && !legacyBreaks && token[0] === '”'
      const tail = closingQuote ? 1.25 * em : /[，。、；！？：”]$/.test(token[0]) ? .75 * em : 0
      const paired = legacyBreaks ? Math.max(0, pairs - em / 2) : pairs
      const allowance = token[0].includes('-') ? capacity : Math.min(capacity, em / 2) + paired
      if (advance <= room + allowance + tail + .05) {
        fit = k + 1
        overflow = advance - room
      }
    }
    if (fit === current) return
    const end = tokens[fit]?.index ?? text.length
    if (overflow > 0) {
      const marks = glyphs.slice(start, end).filter(g => punctuation.test(g.char))
      // 预留少量亚像素取整误差，两端对齐会均分余量。
      for (const mark of marks) mark.squeeze = Math.min(em / 2, (overflow + em * .12) / marks.length)
    }
    if (glyphs[end]?.char === ' ') {
      glyphs[end]!.trailing = true
      if (glyphs[end + 1]) glyphs[end + 1]!.gap = 0
    }
    current = fit
  }
}

function applySpacing(p: HTMLParagraphElement, glyphs: Glyph[]) {
  p.style.setProperty('text-autospace', 'no-autospace')
  p.style.setProperty('text-spacing-trim', 'space-all')
  // 从后往前包裹需改间距的片段，较早的 UTF-16 偏移量保持有效。
  for (const { node, offset, char, gap, squeeze, keep, trailing } of glyphs.reverse()) {
    if (!gap && !squeeze && !keep && !trailing) continue
    const span = p.ownerDocument.createElement('span')
    span.dataset.wordSpacing = 'true'
    span.style.font = 'inherit'
    span.style.color = 'inherit'
    if (gap) span.style[char === '”' ? 'marginRight' : 'marginLeft'] = gap + 'px'
    if (squeeze) {
      span.style.letterSpacing = -squeeze + 'px'
      if (/[（《]/.test(char)) Object.assign(span.style, { position: 'relative', left: -squeeze + 'px' })
    }
    if (keep) span.style.whiteSpace = 'pre'
    // WebKit 在跨页拆段后可能把 pre-wrap 的尾空格独立排成一行。
    if (trailing) span.style.whiteSpace = 'normal'
    const part = node.splitText(offset)
    part.splitText(keep || 1)
    part.before(span)
    span.append(part)
  }
}

export async function prepareEastAsianText(
  root: HTMLElement, readPart: (name: string) => Promise<string | undefined>, signal: AbortSignal,
) {
  const paragraphs = root.querySelectorAll<HTMLParagraphElement>('article > p[style*="line-height:"], article td > p[class]')
  if (!Array.from(paragraphs).some(p => han.test(p.textContent))) return
  const settings = await readPart('word/settings.xml')
  signal.throwIfAborted()
  if (!settings) return
  const xml = new DOMParser().parseFromString(settings, 'application/xml')
  if (wordSetting(xml, 'characterSpacingControl') !== 'compressPunctuation') return
  const legacyBreaks = xml.getElementsByTagNameNS('*', 'doNotUseEastAsianBreakRules').length > 0 &&
    !/^(0|false|off)$/.test(wordSetting(xml, 'doNotUseEastAsianBreakRules') || '')
  const tabStop = Number(wordSetting(xml, 'defaultTabStop')) / 15 // 缇换算为 CSS 像素
  const styles = root.querySelector('article td > p[class]') ? await readPart('word/styles.xml') : undefined
  signal.throwIfAborted()
  const byClass = styles && paragraphStyles(styles)
  const ctx = root.ownerDocument.createElement('canvas').getContext('2d')
  if (!ctx) return
  ctx.fontKerning = 'none'
  for (const p of paragraphs) {
    if (!p.style.lineHeight.endsWith('pt') || p.querySelector(nonText)) continue
    const text = p.textContent
    if (!text.trim() || text.length > 16000 || /[\r\n\u2028\u2029\uD800-\uDFFF]/.test(text)) continue
    const tab = p.querySelector('[data-docx-tab]')
    const hanging = tab && p.style.textAlign === 'left' && parseFloat(p.style.textIndent) < 0
    const table = p.parentElement?.localName === 'td'
    let marker = 0
    if (table) {
      if (tab || !byClass || p.closest('tr')?.cells.length !== 1) continue
      const style = Array.from(p.classList, name => byClass.get(name)).find(Boolean)
      if (!style) continue
      p.dataset.charSpacing = 'true'
      marker = applyTableStyle(p, style, tabStop)
    } else if (!han.test(text) || (!hanging && (tab || p.style.textAlign !== 'justify'))) continue
    const metrics = readGlyphs(p, ctx, table)
    if (!metrics?.em || (!hanging && metrics.glyphs.length !== text.length)) continue
    const { glyphs, em, indent } = metrics
    if (!hanging) {
      fitLines(text, glyphs, em, p.getBoundingClientRect().width, indent + marker, p.style.wordBreak === 'break-all', legacyBreaks)
    }
    applySpacing(p, glyphs)
  }
}
