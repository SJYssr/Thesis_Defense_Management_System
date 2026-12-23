import { applyTableStyle, paragraphStyles, wordSetting } from './paragraphStyles'
import { alignCellWidth } from './tables'
import { songAdvances } from './wordFonts'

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
  opening?: boolean
  spacing: number
  family?: string
}

interface TextOptions {
  table: boolean
  substitute: boolean
  halfSpace: boolean
  mixedFonts: boolean
}

// 部分宋体替代字体采用比例数字和窄引号。表格使用等宽数字时按原字号补足空白。
function tableSpacing(char: string, size: number, width: number, calibrated: boolean) {
  const units = calibrated && songAdvances[char]
  if (units) return units * size - width
  if (/[“”‘’]/.test(char)) return size - width
  if (/\d/.test(char)) return size / 2 - width
  if (/[.,:;]/.test(char)) return Math.max(0, size / 4 - width)
  return 0
}

function readGlyphs(p: HTMLParagraphElement, ctx: CanvasRenderingContext2D, options: TextOptions) {
  const { table, substitute, halfSpace, mixedFonts } = options
  const glyphs: Glyph[] = []
  const walker = p.ownerDocument.createTreeWalker(p, NodeFilter.SHOW_TEXT)
  const style = getComputedStyle(p)
  const words = style.getPropertyValue('--docx-auto-space-de').trim() !== 'false'
  const numbers = style.getPropertyValue('--docx-auto-space-dn').trim() !== 'false'
  const western = (char: string) => (words && /[A-Za-z ]/.test(char)) || (numbers && /\d/.test(char))
  let previous = ''
  let em = 0
  for (let node = walker.nextNode() as Text | null; node; node = walker.nextNode() as Text | null) {
    const parent = node.parentElement!
    if (!node.length || parent.closest('[data-docx-tab]')) continue
    const run = getComputedStyle(parent)
    if (parseFloat(run.letterSpacing) || run.display === 'none') return
    const size = parseFloat(run.fontSize)
    ctx.font = [run.fontStyle, run.fontWeight, run.fontSize, run.fontFamily].join(' ')
    const song = table && /^["']?宋体/.test(run.fontFamily)
    const calibrated = song && substitute && run.fontStyle === 'normal' && run.fontWeight === '400'
    const eastAsia = mixedFonts && parent.style.getPropertyValue('--docx-font-eastasia')
    em = Math.max(em, size)
    for (let offset = 0; offset < node.length; offset++) {
      const char = node.data[offset]!
      const boundary = (han.test(char) && western(previous)) || (western(char) && han.test(previous))
      const width = char.charCodeAt(0) < 0x2e80 ? ctx.measureText(char).width : size
      // 显式空格已包含分隔。中西文自动间隔位于字符之前，半角字宽的补偿位于字符之后。
      const space = (mixedFonts || calibrated || halfSpace) && (char === ' ' || previous === ' ')
      const compact = mixedFonts || (calibrated && /[a-z]/i.test(previous + char))
      let gap = boundary && !space ? size / (compact ? 5 : 4) : 0
      let spacing = 0
      if (halfSpace && char === ' ') spacing = size / 2 - width
      else if (song) {
        const delta = tableSpacing(char, size, width, calibrated)
        if (calibrated && /[\x20-\x7e]/.test(char)) spacing = delta
        else gap += delta
      }
      // 拆分的中西文 run 会把中文引号留在西文字体里。应跟随相邻中文的字体。
      const family = eastAsia && /[“”‘’]/.test(char) ? eastAsia : undefined
      glyphs.push({ node, offset, char, advance: width + gap + spacing, gap, spacing, family, squeeze: 0 })
      previous = char
    }
  }
  return { glyphs, em, indent: parseFloat(style.textIndent) || 0 }
}

function adjacentMarks(left: string, right: string, breakWords: boolean) {
  return (/[），。、；》]/.test(left) || (breakWords && left === '”')) &&
    (/[，、。；：（]/.test(right) || (breakWords && right === '“' && left !== '”'))
}

function squeezeMarks(line: Glyph[], overflow: number, em: number, modern: boolean) {
  // 先收起行尾句读的右侧空白。相邻标点共用半字空白，剩余量分给其他标点。
  let remaining = Math.max(0, overflow + em * .025)
  const last = line[line.length - 1]!
  if (/[，。、；：！？）》”]/.test(last.char)) {
    last.squeeze = Math.min(em / 2, remaining)
    remaining -= last.squeeze
  }
  const marks: Glyph[] = []
  for (let i = 0; i < line.length; i++) {
    const g = line[i]!
    if (g.squeeze || !punctuation.test(g.char)) continue
    const next = line[i + 1]
    if (modern && next && g.char === '”' && next.char === '“') {
      g.squeeze = em / 2
      remaining = Math.max(0, remaining - g.squeeze)
    } else if (next && (modern || !/[“”]/.test(g.char + next.char)) && adjacentMarks(g.char, next.char, modern)) {
      g.squeeze = Math.min(em / 2, remaining)
      remaining -= g.squeeze
    } else marks.push(g)
  }
  for (const mark of marks) mark.squeeze = Math.min(em / 2, remaining / marks.length)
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
        !glyphs.slice(token.index + 1, token.index + token[0].length).some(g => g.gap || g.spacing)) {
      first.keep = token[0].length
    }
  }
  const modern = breakWords && !legacyBreaks
  const hanging = indent < 0 && breakWords && legacyBreaks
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
          if (adjacentMarks(prev, glyph.char, breakWords)) pairs += em / 2
        }
      }
      if (advance > room + 3 * em) break
      if (/[“‘《（【(]$/.test(token[0]) || /[，。；：、！？）》】”’),.:;!?]/.test(text[next] || '')) continue
      // 行尾句读、相邻标点和不可拆的连字符单词可以用到更多的标点留白。
      const closingQuote = modern && token[0] === '”' && text[next] !== '“'
      const opening = modern && /[“（《]/.test(text[token.index - 1] || '')
      const narrow = modern && (text[token.index - 1] === ' ' || /[A-Za-z0-9]/.test(token[0]))
      const tail = closingQuote ? 1.25 * em : opening || /[，。、；！？：”]$/.test(token[0]) ? .75 * em : 0
      const paired = legacyBreaks ? Math.max(0, pairs - em / 2) : pairs
      // 允许拆分西文时不能把单个连接号当作一个完整单词。悬挂引文和单词内部只借四分之一字。
      let allowance = Math.min(capacity, narrow ? em / 4 : em / 2) + paired
      if (hanging) allowance = Math.min(capacity, em / 4)
      else if (!breakWords && token[0].includes('-')) allowance = capacity
      if (advance <= room + allowance + tail + .05) {
        fit = k + 1
        overflow = advance - room
      }
    }
    if (fit === current) return
    const end = tokens[fit]?.index ?? text.length
    if (overflow > 0 || (modern && text.slice(start, end).includes('”“'))) squeezeMarks(glyphs.slice(start, end), overflow, em, modern)
    const first = glyphs[end], second = glyphs[end + 1]
    // WebKit 容易把半角左括号留在上一行。只组合原本相邻且同一 run 内的括号与数字。
    if (first?.char === '(' && first.spacing && second?.node === first.node && second.spacing && /\d/.test(second.char)) {
      first.opening = true
    }
    if (first?.char === ' ') {
      first.trailing = true
      if (modern && second) {
        // 此空格算在下一行内。跨页拆段会丢弃行首空格的可见宽度，把它保留在下一字之前。
        first.spacing = 0
        second.gap += first.advance
      } else if (!breakWords && second) second.gap = 0
    }
    current = fit
  }
}

function applySpacing(p: HTMLParagraphElement, glyphs: Glyph[]) {
  p.style.setProperty('text-autospace', 'no-autospace')
  p.style.setProperty('text-spacing-trim', 'space-all')
  // 从后往前包裹需改间距的片段，较早的 UTF-16 偏移量保持有效。
  for (const { node, offset, char, gap, spacing, squeeze, keep, trailing, opening, family } of glyphs.reverse()) {
    if (!gap && !spacing && !squeeze && !keep && !trailing && !family) continue
    const span = p.ownerDocument.createElement('span')
    span.dataset.wordSpacing = 'true'
    span.style.font = 'inherit'
    span.style.color = 'inherit'
    if (family) span.style.fontFamily = family
    // 窄引号的外侧补白可以直接收回。负字距超过本地字形宽度时浏览器会截断。
    const quote = gap > 0 && /[“”‘’]/.test(char)
    if (gap) span.style[/[”’]/.test(char) ? 'marginRight' : 'marginLeft'] = gap - (quote ? squeeze : 0) + 'px'
    if (spacing || (squeeze && !quote)) span.style.letterSpacing = spacing - (quote ? 0 : squeeze) + 'px'
    if (squeeze && /[（《]/.test(char)) Object.assign(span.style, { position: 'relative', left: -squeeze + 'px' })
    if (keep) span.style.whiteSpace = 'pre'
    // WebKit 在跨页拆段后可能把 pre-wrap 的尾空格独立排成一行。
    if (trailing) span.style.whiteSpace = 'normal'
    const part = node.splitText(offset)
    const rest = part.splitText(keep || 1)
    part.before(span)
    span.append(part)
    if (opening && !rest.length) {
      const next = span.nextElementSibling
      if (next?.hasAttribute('data-word-spacing') && rest.nextSibling === next) {
        const pair = p.ownerDocument.createElement('span')
        pair.style.whiteSpace = 'nowrap'
        pair.style.wordBreak = 'keep-all'
        span.before(p.ownerDocument.createElement('wbr'), pair)
        pair.append(span, next)
      }
    }
  }
}

function enabled(doc: Document, name: string) {
  return doc.getElementsByTagNameNS('*', name).length > 0 && !/^(0|false|off)$/.test(wordSetting(doc, name) || '')
}

export async function prepareEastAsianText(
  root: HTMLElement, readPart: (name: string) => Promise<string | undefined>, signal: AbortSignal,
) {
  const paragraphs = root.querySelectorAll<HTMLParagraphElement>('article p[style*="line-height:"]')
  if (!Array.from(paragraphs).some(p => han.test(p.textContent))) return
  const settings = await readPart('word/settings.xml')
  signal.throwIfAborted()
  if (!settings) return
  const xml = new DOMParser().parseFromString(settings, 'application/xml')
  const control = wordSetting(xml, 'characterSpacingControl')
  if (control !== 'compressPunctuation' && control !== 'doNotCompress') return
  const legacy = enabled(xml, 'doNotUseEastAsianBreakRules')
  const balance = !legacy && enabled(xml, 'balanceSingleByteDoubleByteWidth')
  const tabStop = Number(wordSetting(xml, 'defaultTabStop')) / 15 // 缇换算为 CSS 像素
  const styles = control === 'compressPunctuation' && root.querySelector('article td > p[class]')
    ? await readPart('word/styles.xml') : undefined
  signal.throwIfAborted()
  const byClass = styles ? paragraphStyles(styles) : undefined
  const ctx = root.ownerDocument.createElement('canvas').getContext('2d')
  if (!ctx) return
  ctx.fontKerning = 'none'
  const substitute = root.dataset.songti === 'true'
  for (const p of paragraphs) {
    const table = p.parentElement?.localName === 'td'
    if ((!table && p.parentElement?.localName !== 'article') || !p.style.lineHeight.endsWith('pt') || p.querySelector(nonText)) continue
    const text = p.textContent
    if (!text.trim() || text.length > 16000 || /[\r\n\u2028\u2029\uD800-\uDFFF]/.test(text)) continue
    const tab = p.querySelector('[data-docx-tab]')
    const hanging = tab && p.style.textAlign === 'left' && parseFloat(p.style.textIndent) < 0
    let marker = 0
    const mixedFonts = control === 'doNotCompress'
    const shortCell = table && (p.closest('tr')?.cells.length !== 1 || (!p.className && p.style.textAlign === 'right'))
    if (mixedFonts) {
      // 未对齐到网格的固定行距混排。保留普通标点原宽，只处理字体切换和中西文自动间隔。
      if (tab || p.style.getPropertyValue('--docx-snap-to-grid').trim() !== '0' ||
          !p.querySelector('.docx-font-eastasia') || !han.test(text)) continue
    } else if (table) {
      if (tab) continue
      const style = Array.from(p.classList, name => byClass?.get(name)).find(Boolean)
      if (style && !shortCell) {
        marker = applyTableStyle(p, style, tabStop)
      } else {
        // 不带样式的表头和说明段也能直接声明网格。仅修正简单文本，保留制表符和显式断行。
        if (p.className || !p.dataset.docxParagraphGridMultiple || p.style.wordBreak ||
            !p.style.getPropertyValue('--docx-auto-space-de')) continue
        if (shortCell) {
          if (!substitute || !/[0-9a-z/]/i.test(text) || !/^[\p{Script=Han}a-z\d/ ]+$/iu.test(text)) continue
        } else if (!/^[\p{Script=Han}\p{P}]+$/u.test(text)) continue
        p.style.wordBreak = 'break-all'
      }
      p.dataset.charSpacing = 'true'
    } else if (!han.test(text) || (!hanging && (tab || p.style.textAlign !== 'justify'))) continue
    if (table) alignCellWidth(p)
    const metrics = readGlyphs(p, ctx, { table, substitute, mixedFonts, halfSpace: table && balance && !shortCell })
    if (!metrics?.em || (!hanging && metrics.glyphs.length !== text.length)) continue
    const { glyphs, em, indent } = metrics
    if (!mixedFonts && !shortCell && !hanging) {
      fitLines(text, glyphs, em, p.getBoundingClientRect().width, indent + marker, p.style.wordBreak === 'break-all', legacy)
    }
    applySpacing(p, glyphs)
  }
}
