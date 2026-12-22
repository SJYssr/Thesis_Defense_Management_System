import JSZip from 'jszip'

const ns = 'http://www.w3.org/2000/svg'

// 排版器为组合图形中的直线保留了位置和线色，但会画成矩形并丢失箭头。
// 从原件里读取 DrawingML 的方向和端点。只创建固定的 SVG 元素，不插入文档提供的标记。
export async function restoreConnectors(root: HTMLElement, original: Blob, signal: AbortSignal) {
  const candidates = root.querySelectorAll<HTMLElement>('article span[title]:empty')
  if (!candidates.length) return
  const lines = new Map<string, HTMLElement[]>()
  for (const el of candidates) {
    if (el.style.position !== 'absolute' || !el.style.borderTopWidth) continue
    const matches = lines.get(el.title) || []
    matches.push(el)
    lines.set(el.title, matches)
  }
  if (!lines.size) return
  const zip = await JSZip.loadAsync(original)
  const xml = await zip.file('word/document.xml')?.async('string')
  if (!xml || signal.aborted) return
  const document = new DOMParser().parseFromString(xml, 'application/xml')
  for (const geo of document.querySelectorAll('prstGeom[prst="straightConnector1"], prstGeom[prst="line"]')) {
    const shape = geo.parentElement
    const label = shape?.parentElement?.querySelector('cNvPr')
    const name = label?.getAttribute('title') || label?.getAttribute('name')
    const target = name && lines.get(name)?.shift()
    const transform = shape?.querySelector('xfrm')
    const stroke = shape?.querySelector('ln')
    if (!target || !transform || !stroke || Number(transform.getAttribute('rot'))) continue
    drawLine(target, transform, stroke)
  }
}

function drawLine(el: HTMLElement, transform: Element, stroke: Element) {
  const style = getComputedStyle(el)
  const color = style.borderTopColor
  const weight = parseFloat(style.borderTopWidth)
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
      return weight * (size === 'sm' ? 3 : size === 'lg' ? 7 : 5)
    }
    const w = dimension('w') / 2
    const arrow = doc.createElementNS(ns, 'path')
    arrow.setAttribute('d', 'M0 ' + -w + ' L' + dimension('len') + ' 0 L0 ' + w)
    arrow.setAttribute('fill', type === 'arrow' ? 'none' : color)
    if (type !== 'arrow') arrow.setAttribute('stroke', 'none')
    const direction = end === 'tailEnd' ? 1 : -1
    const offset = (direction === 1 ? length : 0) - direction * dimension('len')
    arrow.setAttribute('transform', 'translate(' + offset + ' 0) scale(' + direction + ' 1)')
    group.append(arrow)
  }
  svg.append(group)
  el.append(svg)
}
