const ns = 'http://www.w3.org/2000/svg'

// 排版器为组合图形保留了位置和线色，但会把直线画成矩形并丢失箭头。
// 从 DrawingML 读取线宽、方向和端点，只创建固定的 SVG 元素，不插入文档提供的标记。
export async function restoreShapeStrokes(
  root: HTMLElement, readPart: (name: string) => Promise<string | undefined>, signal: AbortSignal,
) {
  const candidates = root.querySelectorAll<HTMLElement>('article span[title]')
  if (!candidates.length) return
  const lines = new Map<string, HTMLElement[]>()
  for (const el of candidates) {
    if (el.style.position !== 'absolute' || !el.style.borderTopWidth) continue
    const matches = lines.get(el.title) || []
    matches.push(el)
    lines.set(el.title, matches)
  }
  if (!lines.size) return
  const xml = await readPart('word/document.xml')
  if (!xml || signal.aborted) return
  const document = new DOMParser().parseFromString(xml, 'application/xml')
  for (const geo of document.querySelectorAll('prstGeom[prst="straightConnector1"], prstGeom[prst="line"], prstGeom[prst="rect"]')) {
    const shape = geo.parentElement
    const label = shape?.parentElement?.querySelector('cNvPr')
    const name = label?.getAttribute('title') || label?.getAttribute('name')
    const target = name && lines.get(name)?.shift()
    const transform = shape?.querySelector('xfrm')
    const stroke = shape?.querySelector('ln')
    if (!target || !transform || !stroke || Number(transform.getAttribute('rot'))) continue
    if (geo.getAttribute('prst') === 'rect') {
      if (geo.closest('wgp') && target.style.borderStyle === 'solid' && /^\d+(\.\d+)?pt$/.test(target.style.borderWidth)) {
        drawFrame(target)
      }
    } else if (target.matches(':empty')) {
      drawLine(target, transform, stroke)
    }
  }
}

// 组合框的边线以轮廓为中心，HTML 的 border 却会挤占框内文字空间且截断小数。
function drawFrame(el: HTMLElement) {
  const doc = el.ownerDocument
  const svg = doc.createElementNS(ns, 'svg')
  svg.style.cssText = 'position:absolute;inset:0;width:100%;height:100%;overflow:visible;pointer-events:none'
  const rect = doc.createElementNS(ns, 'rect')
  rect.setAttribute('width', '100%')
  rect.setAttribute('height', '100%')
  rect.setAttribute('stroke-width', String(parseFloat(el.style.borderWidth) / .75))
  rect.setAttribute('stroke', getComputedStyle(el).borderTopColor)
  rect.setAttribute('fill', 'none')
  el.style.border = 'none'
  el.style.overflow = 'visible'
  svg.append(rect)
  el.append(svg)
}

function drawLine(el: HTMLElement, transform: Element, stroke: Element) {
  const style = getComputedStyle(el)
  const color = style.borderTopColor
  // CSS 边框会按屏幕像素取整。DrawingML 的线宽用 EMU 保存，1 CSS 像素对应 9525 EMU。
  const specified = Number(stroke.getAttribute('w')) / 9525
  const weight = specified > 0 && Number.isFinite(specified) ? specified : parseFloat(style.borderTopWidth)
  if (!weight) return
  const doc = el.ownerDocument
  const svg = doc.createElementNS(ns, 'svg')
  const flip = (axis: string) => /^(1|true)$/.test(transform.getAttribute('flip' + axis) || '')
  el.style.border = 'none'
  el.style.overflow = 'visible'
  const { width, height } = el.getBoundingClientRect()
  const x = flip('H') ? width : 0
  const y = flip('V') ? height : 0
  const length = Math.hypot(width, height)
  const angle = Math.atan2(height - 2 * y, width - 2 * x) * 180 / Math.PI
  svg.style.cssText = 'overflow:visible;position:absolute;left:0;top:0;width:1px;height:1px'
  const group = doc.createElementNS(ns, 'g')
  group.setAttribute('transform', 'translate(' + x + ' ' + y + ') rotate(' + angle + ')')
  group.setAttribute('stroke', color)
  group.setAttribute('stroke-width', String(weight))
  const line = doc.createElementNS(ns, 'line')
  line.setAttribute('x2', String(length))
  group.append(line)
  for (const end of ['headEnd', 'tailEnd']) {
    const tip = stroke.querySelector(end)
    const type = tip?.getAttribute('type')
    if (!tip || !type || type === 'none') continue
    const dimension = (name: string) => {
      const size = tip.getAttribute(name)
      // 细线的实心三角箭头仍有最小尺寸，中号为 6 磅。
      const unit = type === 'triangle' ? Math.max(weight, 8 / 5) : weight
      return unit * (size === 'sm' ? 3 : size === 'lg' ? 7 : 5)
    }
    const w = dimension('w') / 2
    const arrow = doc.createElementNS(ns, 'path')
    const depth = Math.min(dimension('len'), length)
    arrow.setAttribute('d', 'M0 ' + -w + ' L' + depth + ' 0 L0 ' + w)
    arrow.setAttribute('fill', type === 'arrow' ? 'none' : color)
    if (type !== 'arrow') arrow.setAttribute('stroke', 'none')
    const direction = end === 'tailEnd' ? 1 : -1
    const offset = (direction === 1 ? length : 0) - direction * depth
    arrow.setAttribute('transform', 'translate(' + offset + ' 0) scale(' + direction + ' 1)')
    group.append(arrow)
  }
  svg.append(group)
  el.append(svg)
}
