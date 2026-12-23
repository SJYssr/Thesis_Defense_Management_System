// 中文 Word 常用中文族名，浏览器用 local() 按字体全名或 PostScript 名称查找。
// 仅尝试本机字体，文档内嵌的字体优先。替代字体的校准不应用到原生宋体、黑体。
const fonts = [
  {
    name: '宋体', original: ['SimSun', '汉仪书宋二KW', 'HYShuSongErKW'],
    substitute: ['STSongti-SC-Light', 'STSong'], flag: 'songti',
    other: ['SimSong-Regular', 'Songti SC', 'Noto Serif CJK SC'],
  },
  {
    name: '黑体', original: ['SimHei', '汉仪中黑KW', 'HYZhongHeiKW'],
    substitute: ['STHeiti', 'STHeitiSC-Medium'], flag: 'heiti',
    other: ['Heiti SC', 'PingFangSC-Regular', 'Noto Sans CJK SC'],
  },
]

export async function prepareWordFonts(root: HTMLElement, signal: AbortSignal) {
  const doc = root.ownerDocument
  const Face = doc.defaultView?.FontFace
  if (!Face || !doc.fonts) return

  await Promise.all(fonts.map(async ({ name, original, substitute, flag, other }) => {
    if (!root.querySelector(`[style*="${name}"]`)) return
    if (Array.from(doc.fonts).some(face => face.family.replace(/["']/g, '') === name)) return
    for (const group of [original, substitute, other]) {
      signal.throwIfAborted()
      const source = group.map(font => `local("${font}")`).join(', ')
      const face = await new Face(name, source).load().catch(() => null)
      if (!face) continue
      signal.throwIfAborted()
      doc.fonts.add(face)
      if (group === substitute) root.dataset[flag] = 'true'
      return
    }
  }))
}

// 部分表格把英文、引文和数字也指定为宋体。macOS 宋体替代字库的比例字宽与原件不同。
// 以字号为单位记录从 WPS 混排样张测得的近似字宽。未校准的字符沿用本机字宽。
export const songAdvances: Readonly<Record<string, number>> = {
  '+': .56, '/': .28, ' ': .5, '[': .27, ']': .27, '(': .28, ')': .28, '-': .54,
  A: .66, C: .63, D: .668, F: .57, H: .73, I: .35, J: .39, K: .655,
  L: .565, M: .79, N: .67, P: .58, R: .715, S: .48, T: .54, V: .72,
  a: .447, c: .455, d: .49, e: .432, g: .45, h: .515, i: .285, k: .54,
  l: .282, m: .735, n: .495, o: .437, p: .525, r: .324, s: .384, t: .274,
  u: .51, v: .435, w: .615, x: .455, y: .455,
}
