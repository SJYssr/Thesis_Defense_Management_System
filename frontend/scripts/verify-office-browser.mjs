// 在 frontend 运行 CHROMIUM_BINARY=/path/to/chromium npm run verify:office。
// 用项目已有的 python-docx、python-pptx 在内存里合成材料，无需账号和数据库。
import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { existsSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { chromium, webkit } from 'playwright-core'
import { createServer } from 'vite'

const python = process.env.PYTHON_BINARY || fileURLToPath(new URL('../../backend/.venv/bin/python', import.meta.url))
const samples = JSON.parse(execFileSync(python, ['-c', `
import base64, io, json
from docx import Document
from docx.shared import Inches, Pt
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.oxml import OxmlElement, parse_xml
from docx.enum.style import WD_STYLE_TYPE
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn
from PIL import Image
from pptx import Presentation

def encode(doc):
    stream = io.BytesIO()
    doc.save(stream)
    return base64.b64encode(stream.getvalue()).decode()

# 空签字区和末段分别落在续页，检查两者都不会被当作空内容清除。
def signature_table(remaining):
    grid = Document()
    section = grid.sections[0]
    section.page_height = Pt(336)
    section.top_margin = section.bottom_margin = Pt(36)
    table = grid.add_table(rows=8, cols=2)
    table.autofit = False
    table.style = 'Table Grid'
    for col, width in zip(table.columns, (13, 280)):
        col.width = Pt(width)
        for cell in col.cells:
            cell.width = Pt(width)
    table.cell(0, 0).merge(table.cell(0, 1)).text = "指导记录"
    caption = table.cell(1, 0).merge(table.cell(6, 0)).paragraphs[0]
    caption.paragraph_format.space_after = Pt(0)
    caption.paragraph_format.line_spacing = Pt(20)
    caption.add_run("进度安排").font.size = Pt(12)
    for i, height in enumerate([216, 26, *[remaining] * 5, 38]):
        table.rows[i].height = Pt(height)
        if 0 < i < 7:
            table.cell(i, 1).text = "阶段 " + str(i)
    grid.add_paragraph()
    return grid

def chinese_report():
    report = Document()
    control = report.settings.element.find(qn('w:characterSpacingControl'))
    if control is None:
        control = OxmlElement('w:characterSpacingControl')
        report.settings.element.append(control)
    control.set(qn('w:val'), 'compressPunctuation')
    return report

def typeset_report():
    report = chinese_report()
    section = report.sections[0]
    section.page_width = Pt(216)
    section.left_margin = section.right_margin = Pt(48)
    for text in ('中文段落，行尾留标点。下一行', '项目 AI-2026 编号'):
        p = report.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
        p.paragraph_format.line_spacing = Pt(18)
        p.add_run(text).font.size = Pt(12)
    # 组合图中的空框和带箭头连接线。线宽为 0.95 磅，不能取整为 CSS 边框宽度。
    report.add_paragraph().add_run()._r.append(parse_xml("""
    <w:drawing xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"
        xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"
        xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"
        xmlns:wpg="http://schemas.microsoft.com/office/word/2010/wordprocessingGroup"
        xmlns:wps="http://schemas.microsoft.com/office/word/2010/wordprocessingShape">
      <wp:inline><wp:extent cx="1270000" cy="381000"/><wp:docPr id="1" name="组合"/>
        <a:graphic><a:graphicData uri="http://schemas.microsoft.com/office/word/2010/wordprocessingGroup">
          <wpg:wgp><wpg:cNvGrpSpPr/><wpg:grpSpPr>
            <a:xfrm><a:off x="0" y="0"/><a:ext cx="1270000" cy="381000"/>
              <a:chOff x="0" y="0"/><a:chExt cx="1270000" cy="381000"/></a:xfrm>
          </wpg:grpSpPr>
          <wps:wsp><wps:cNvPr id="2" name="起点"/><wps:cNvSpPr/><wps:spPr>
            <a:xfrm><a:off x="12700" y="12700"/><a:ext cx="444500" cy="355600"/></a:xfrm>
            <a:prstGeom prst="rect"><a:avLst/></a:prstGeom>
            <a:ln w="12700"><a:solidFill><a:srgbClr val="234255"/></a:solidFill></a:ln>
          </wps:spPr><wps:bodyPr/></wps:wsp>
          <wps:wsp><wps:cNvPr id="3" name="连接"/><wps:cNvCnPr/><wps:spPr>
            <a:xfrm><a:off x="457200" y="190500"/><a:ext cx="762000" cy="0"/></a:xfrm>
            <a:prstGeom prst="straightConnector1"><a:avLst/></a:prstGeom>
            <a:ln w="12065"><a:solidFill><a:srgbClr val="234255"/></a:solidFill>
              <a:tailEnd type="triangle" w="med" len="med"/></a:ln>
          </wps:spPr><wps:bodyPr/></wps:wsp></wpg:wgp>
        </a:graphicData></a:graphic>
      </wp:inline>
    </w:drawing>"""))
    return report

# 只用合成文本。兼容开关不同的同一份表格应当采用不同的半角空格策略。
def mixed_report(legacy):
    report = chinese_report()
    compat = report.settings.element.find(qn("w:compat"))
    for name in ["adjustLineHeightInTable", "balanceSingleByteDoubleByteWidth"]:
        compat.append(OxmlElement("w:" + name))
    flag = OxmlElement("w:doNotUseEastAsianBreakRules")
    flag.set(qn('w:val'), '1' if legacy else '0')
    compat.append(flag)
    grid = report.sections[0]._sectPr.find(qn('w:docGrid'))
    grid.set(qn("w:type"), "lines")
    grid.set(qn("w:linePitch"), "320")
    style = report.styles.add_style("MixedBody", WD_STYLE_TYPE.PARAGRAPH)
    style.paragraph_format.first_line_indent = Pt(24)
    style.element.pPr.ind.set(qn("w:firstLineChars"), "200")
    wrap = OxmlElement("w:wordWrap")
    wrap.set(qn("w:val"), "0")
    style.element.pPr.append(wrap)
    table = report.add_table(rows=1, cols=1)
    table.style = "Table Grid"
    def paragraph(value, font='宋体'):
        cell = table.cell(0, 0)
        p = cell.add_paragraph() if cell.text else cell.paragraphs[0]
        p.style = style
        p.paragraph_format.line_spacing = 1.5
        p.paragraph_format.space_after = Pt(0)
        r = p.add_run(value)
        r.font.size = Pt(12)
        r.font.name = font
        r._r.rPr.rFonts.set(qn('w:eastAsia'), font)
        return p, r
    p, r = paragraph("（一）阶段目标")
    r.bold = True
    num = p._p.get_or_add_pPr().get_or_add_numPr()
    num.get_or_add_numId().val = 0
    paragraph("甲乙，实施情况）；研究计划“内容”“安排” [12] (2)结论")
    paragraph("Data Table", "Times New Roman")
    paragraph("间距A自行指定")[1]._r.rPr.append(parse_xml(
        '<w:spacing xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" w:val="20"/>'))
    paragraph("")
    # 表格内宽约 111 磅，每个汉字 12 磅。启用东亚换行后相邻标点可让第十个字留在首行。
    narrow = report.add_table(rows=1, cols=1)
    narrow.autofit = False
    narrow.columns[0].width = narrow.cell(0, 0).width = Pt(122)
    margins = OxmlElement("w:tcMar")
    for side in ("left", "right"):
        edge = OxmlElement("w:" + side)
        edge.set(qn("w:type"), "dxa")
        edge.set(qn("w:w"), "108")
        margins.append(edge)
    narrow.cell(0, 0)._tc.get_or_add_tcPr().append(margins)
    p = narrow.cell(0, 0).paragraphs[0]
    p.paragraph_format.line_spacing = 1.5
    p._p.pPr.append(OxmlElement('w:autoSpaceDE'))
    r = p.add_run("甲乙丙丁）；戊己庚辛壬癸")
    r.font.name = '宋体'
    r.font.size = Pt(12)
    r._r.rPr.rFonts.set(qn('w:eastAsia'), '宋体')
    return report

def fixed_log():
    from docx.enum.table import WD_ROW_HEIGHT_RULE
    log = chinese_report()
    log.settings.element.find(qn("w:characterSpacingControl")).set(qn("w:val"), "doNotCompress")
    table = log.add_table(rows=2, cols=2)
    table.autofit = False
    table.style = "Table Grid"
    for col, width in zip(table.columns, [65, 250]):
        col.width = Pt(width)
        for cell in col.cells:
            cell.width = Pt(width)
            margins = OxmlElement("w:tcMar")
            for key in ("top", "bottom"):
                edge = OxmlElement("w:" + key)
                edge.set(qn("w:type"), "dxa")
                edge.set(qn("w:w"), "80")
                margins.append(edge)
            cell._tc.get_or_add_tcPr().append(margins)
    for row, rule in zip(table.rows, [WD_ROW_HEIGHT_RULE.AT_LEAST, WD_ROW_HEIGHT_RULE.EXACTLY]):
        row.height = Pt(70)
        row.height_rule = rule
    p = table.cell(0, 1).paragraphs[0]
    p.paragraph_format.line_spacing = Pt(20)
    grid = OxmlElement("w:snapToGrid")
    grid.set(qn("w:val"), "0")
    p._p.pPr.append(grid)
    run = p.add_run("本周第2次试验记录“结果”")
    run.font.name = "Times New Roman"
    run.font.size = Pt(13)
    run._r.rPr.rFonts.set(qn("w:eastAsia"), "Songti SC")
    run._r.rPr.rFonts.set(qn("w:hint"), "eastAsia")
    table.cell(0, 0).text = "记录"
    table.cell(1, 0).text = "签字"
    return log

def grid_report():
    report = chinese_report()
    section = report.sections[0]
    section.page_height = Pt(306)
    section.top_margin = section.bottom_margin = Pt(30)
    report.settings.element.find(qn('w:compat')).append(OxmlElement('w:adjustLineHeightInTable'))
    grid = section._sectPr.find(qn('w:docGrid'))
    grid.set(qn('w:type'), 'lines')
    grid.set(qn('w:linePitch'), '320')
    style = report.styles.add_style('GridBody', WD_STYLE_TYPE.PARAGRAPH)
    style.font.size = Pt(12)
    style.paragraph_format.first_line_indent = Pt(36)
    style.element.pPr.ind.set(qn('w:firstLineChars'), '200')
    style.paragraph_format.space_after = Pt(0)
    style.paragraph_format.line_spacing = 1.5
    table = report.add_table(rows=1, cols=1)
    table.style = 'Table Grid'
    cell = table.cell(0, 0)
    for i in range(26):
        p = cell.add_paragraph() if i else cell.paragraphs[0]
        p.style = style
        p.add_run("表格行" + str(i)).font.size = Pt(12)
    return report

doc = Document()
doc.add_heading("开题报告", 1)
row = doc.add_table(rows=1, cols=2).rows[0]
row.cells[0].text = "研究计划"
dates = row.cells[1].paragraphs[0]
dates.paragraph_format.line_spacing = Pt(19)
run = dates.add_run("开始日期\\n结束日期")
scale = OxmlElement("w:w")
scale.set(qn("w:val"), "85")
run._r.get_or_add_rPr().append(scale)
image = io.BytesIO()
Image.new("RGB", (12, 12), "#28765c").save(image, "PNG")
doc.add_picture(image, width=Inches(1))
link = OxmlElement("w:hyperlink")
link.set(qn("r:id"), doc.part.relate_to("https://example.invalid/private", RT.HYPERLINK, is_external=True))
link.append(doc.add_paragraph().add_run("引用资料")._r)
doc.add_paragraph()._p.append(link)
doc.add_page_break()
doc.add_paragraph("指导教师签字")
report = Document()
for page in range(1, 8):
    if page > 1:
        report.add_page_break()
    report.add_paragraph("章节 " + str(page))
slides = Presentation()
for title in ["中期检查", "工作进度"]:
    slides.slides.add_slide(slides.slide_layouts[1]).shapes.title.text = title
print(json.dumps(dict(docx=encode(doc), pptx=encode(slides), report=encode(report),
                      grid=encode(grid_report()), typeset=encode(typeset_report()),
                      legacyGrid=encode(mixed_report(True)), modernGrid=encode(mixed_report(False)),
                      fixedLog=encode(fixed_log()), blank_row=encode(signature_table(50)), blank_end=encode(signature_table(44)))))
`], { encoding: 'utf8' }))

const server = await createServer({
  server: { host: '127.0.0.1', hmr: false, port: 0 },
  optimizeDeps: { include: ['vue', '@file-viewer/doc', '@file-viewer/docx', '@file-viewer/pptx', 'jszip'] },
})
let browser
try {
  await server.listen()
  const base = server.resolvedUrls.local[0]
  const html = await server.transformIndexHtml('/preview.html', `<!doctype html>
    <html lang="zh-CN"><body style="margin:0"><div id="app"></div>
    <script type="module">
      import { createApp, h, shallowRef } from 'vue'
      import Preview from '/src/components/OfficePreview.vue'
      const current = shallowRef()
      createApp({ render: () => current.value && h(Preview, current.value) }).mount('#app')
      let revision = 0
      window.preview = ([data, format]) => {
        const bytes = Uint8Array.from(atob(data), c => c.charCodeAt(0))
        current.value = { key: ++revision, file: new Blob([bytes]), format, filename: 'test.' + format }
      }
    </script></body></html>`)
  browser = process.argv.includes('--webkit')
    ? await webkit.launch()
    : await chromium.launch({ executablePath: process.env.CHROMIUM_BINARY })
  const page = await browser.newPage({ viewport: { width: 960, height: 900 } })
  page.setDefaultTimeout(12000)
  page.on('response', r => { if (r.status() >= 400) console.error(r.status(), r.url()) })
  const errors = []
  const workers = new Set()
  page.on('pageerror', error => { console.error(error.message); errors.push(error.message) })
  page.on('worker', worker => workers.add(new URL(worker.url()).pathname))
  await page.route('**/*', route => {
    const url = route.request().url()
    if (!url.startsWith(base) && !url.startsWith('blob:' + base)) {
      errors.push('预览尝试访问站外资源')
      return route.abort()
    }
    if (url === base + 'preview.html') return route.fulfill({ contentType: 'text/html', body: html })
    return route.continue()
  })
  await page.goto(base + 'preview.html')
  await page.waitForFunction(() => !!window.preview)
  const show = (format, data = samples[format]) => page.evaluate(args => window.preview(args), [data, format])
  const frame = page.frameLocator('iframe.office-frame')
  const button = name => page.getByRole('button', { name, exact: true })
  const counter = page.locator('.office-tools span[aria-live]')
  await show('docx', samples.report)
  const checkPage = n => page.getByText(n + ' / 7', { exact: true }).waitFor()
  await checkPage(1)
  const sheets = frame.locator('section.docx')
  assert.equal(await sheets.count(), 7)
  await page.locator('iframe').hover()
  // 真实滚轮不经过翻页按钮。在 WebKit 的无脚本沙箱里，子窗口的滚动回调不会触发。
  const step = await sheets.evaluateAll(items =>
    items[1].getBoundingClientRect().top - items[0].getBoundingClientRect().top)
  for (let n = 2; n <= 7; n++) {
    await page.mouse.wheel(0, Math.round(step))
    await checkPage(n)
  }
  await page.mouse.wheel(0, -Math.ceil(step * 7))
  await checkPage(1)
  await button('下一页').click()
  await checkPage(2)
  await button('放大').click()
  await page.setViewportSize({ width: 380, height: 800 })
  await button('恢复适应宽度').click()
  await frame.locator('body').evaluate(body => body.ownerDocument.defaultView.scrollTo(0, body.scrollHeight))
  await checkPage(7)
  await page.setViewportSize({ width: 960, height: 900 })
  await checkPage(7)
  await button('上一页').click()
  await checkPage(6)
  await show('docx')
  await counter.waitFor()
  assert.equal(await counter.innerText(), '1 / 2')
  assert.equal(await page.locator('iframe').getAttribute('sandbox'), 'allow-same-origin')
  assert.equal(await frame.locator('input:enabled,textarea:enabled,select:enabled,[contenteditable]:not([contenteditable="false"])').count(), 0)
  assert.equal(await frame.locator('a[href^="https:"]').count(), 0)
  assert.equal(await frame.locator('section.docx img').evaluate(img => img.naturalWidth), 12)
  const dates = frame.locator('td').last()
  assert.match(await dates.innerText(), /开始日期\s*结束日期/)
  assert.ok(await dates.evaluate(cell => cell.offsetHeight > 40), '两行日期不应重叠')
  await button('下一页').click()
  assert.equal(await counter.innerText(), '2 / 2')
  assert.match(await frame.locator('section.docx').last().innerText(), /指导教师签字/)
  await button('放大').click()
  await button('恢复适应宽度').click()
  await page.setViewportSize({ width: 380, height: 800 })
  await page.waitForFunction(() => {
    const body = document.querySelector('iframe')?.contentDocument?.body
    return body && body.clientWidth > 0 && body.clientWidth <= 380 && body.scrollWidth <= body.clientWidth + 1
  })
  assert.ok(await frame.locator('body').evaluate(body => body.scrollWidth <= body.clientWidth + 1))
  for (const [sample, rows] of [[samples.blank_row, 1], [samples.blank_end, 0]]) {
    await show('docx', sample)
    await frame.getByText('阶段 6', { exact: true }).waitFor()
    await counter.waitFor()
    const sections = frame.locator('section.docx')
    assert.equal(await sections.count(), 3)
    assert.equal(await sections.nth(2).locator('tr').count(), rows)
    assert.equal(await sections.nth(2).locator('article').innerText().then(t => t.trim()), '')
    assert.deepEqual(await frame.locator('td[rowspan]').allTextContents(), ['进', '度安排'])
    assert.equal(await sections.locator('tr').count(), 8)
  }
  await show('docx', samples.typeset)
  await counter.waitFor()
  const reportBody = frame.locator('section.docx article')
  const paragraphs = (await reportBody.locator(':scope > p').allTextContents()).join('')
  assert.equal(paragraphs, '中文段落，行尾留标点。下一行项目 AI-2026 编号')
  assert.ok(await reportBody.locator('span[data-word-spacing]').evaluateAll(spans =>
    spans.some(s => parseFloat(s.style.letterSpacing) < 0 && /[，。]/.test(s.textContent))), '应按设置收紧行尾标点')
  assert.equal(await reportBody.locator('span[data-word-spacing]').filter({ hasText: /^AI-2026$/ }).count(), 1)
  assert.equal(await reportBody.locator('span[title="起点"] svg rect').count(), 1)
  const connector = reportBody.locator('span[title="连接"] svg g')
  assert.equal(await connector.locator('line').count(), 1)
  assert.equal(await connector.locator('path').count(), 1)
  assert.ok(Math.abs(Number(await connector.getAttribute('stroke-width')) - 12065 / 9525) < .001)
  await show('docx', samples.grid)
  await frame.getByText('表格行25', { exact: true }).waitFor()
  await counter.waitFor()
  assert.equal(await sheets.count(), 3)
  const parts = await sheets.evaluateAll(items => items.map(sheet => {
    const cells = [...sheet.querySelectorAll('article td')]
    const first = getComputedStyle(cells[0].querySelector('p'))
    return {
      lines: cells.map(cell => cell.textContent),
      indent: parseFloat(first.textIndent),
      height: parseFloat(first.lineHeight),
      top: parseFloat(getComputedStyle(cells[0]).borderTopWidth),
      bottom: parseFloat(getComputedStyle(cells.at(-1)).borderBottomWidth),
      inner: cells.slice(1, -1).some(cell => parseFloat(getComputedStyle(cell).borderTopWidth) > 0),
    }
  }))
  assert.deepEqual(parts.map(s => s.lines.length), [10, 10, 6])
  assert.deepEqual(parts.flatMap(s => s.lines), Array.from({ length: 26 }, (_, i) => '表格行' + i))
  for (const part of parts) {
    assert.ok(Math.abs(part.indent - 32) < .1, '按两字符缩进')
    assert.ok(Math.abs(part.height - 32) < .1, '按文档网格计算 1.5 倍行距')
    assert.ok(part.top > 0 && part.bottom > 0 && !part.inner, '续表应保留外框且无额外横线')
  }
  for (const legacy of [true, false]) {
    await show('docx', legacy ? samples.legacyGrid : samples.modernGrid)
    await counter.waitFor()
    const metrics = await frame.locator('article td > p').evaluateAll(paragraphs => {
      const [caption, body, latin, explicit, blank] = paragraphs
      const run = caption.querySelector('span')
      const spacing = latin.querySelector('[data-word-spacing]')
      const font = getComputedStyle(run)
      return {
        title: caption.textContent,
        indent: parseFloat(getComputedStyle(caption).textIndent),
        text: body.textContent,
        weight: font.fontWeight,
        substitute: Boolean(run.closest('[data-songti]')),
        stroke: parseFloat(font.webkitTextStrokeWidth),
        space: spacing?.textContent,
        explicit: explicit.querySelector('[data-word-spacing]') !== null,
        blankHeight: blank.offsetHeight,
        lineHeight: parseFloat(getComputedStyle(blank).lineHeight),
      }
    })
    const line = await frame.locator('article table').last().locator('p').first().evaluate(p => {
      const walker = p.ownerDocument.createTreeWalker(p, NodeFilter.SHOW_TEXT)
      const range = p.ownerDocument.createRange()
      let origin
      let first = ''
      while (walker.nextNode()) {
        const node = walker.currentNode
        for (let i = 0; i < node.length; i++) {
          range.setStart(node, i)
          range.setEnd(node, i + 1)
          const { top } = range.getBoundingClientRect()
          origin ??= top
          if (Math.abs(top - origin) < 4) first += node.data[i]
        }
      }
      return { first, squeeze: p.querySelectorAll('[data-word-spacing]').length, local: !!p.closest('[data-songti]') }
    })
    assert.equal(line.squeeze > 0, !legacy, '连续标点按文档设置压缩')
    if (line.local) assert.equal(line.first, legacy ? '甲乙丙丁）；戊己庚' : '甲乙丙丁）；戊己庚辛')
    assert.equal(metrics.title, '（一）阶段目标')
    assert.equal(metrics.indent, 0, '取消编号的标题不应继承列表缩进')
    assert.equal(metrics.text, '甲乙，实施情况）；研究计划“内容”“安排” [12] (2)结论')
    assert.equal(metrics.weight, '700')
    if (metrics.substitute) assert.ok(metrics.stroke > 0, '仅在使用替代宋体时补偿合成粗体')
    assert.equal(metrics.space, legacy ? undefined : ' ', '按文档兼容设置处理西文单词间的空格')
    assert.equal(metrics.explicit, false, '保留用户指定的字距')
    assert.ok(Math.abs(metrics.blankHeight - metrics.lineHeight) < 1, '签名区空段应保留完整的网格行高')
  }
  await show('docx', samples.fixedLog)
  await counter.waitFor()
  const fixed = await frame.locator('article table').evaluate(table => {
    const [min, exact] = table.rows
    const p = min.cells[1].querySelector('p')
    const chinese = p.querySelector('.docx-font-eastasia')
    const quote = [...p.querySelectorAll('[data-word-spacing]')].find(span => span.textContent === '“')
    return {
      width: table.offsetWidth, first: min.cells[0].offsetWidth,
      min: min.offsetHeight, exact: exact.offsetHeight,
      text: p.textContent, size: chinese && parseFloat(getComputedStyle(chinese).fontSize),
      quote: quote?.style.fontFamily,
    }
  })
  assert.equal(fixed.text, '本周第2次试验记录“结果”')
  assert.ok(Math.abs(fixed.width - 315 * 4 / 3) <= 2 && Math.abs(fixed.first - 65 * 4 / 3) <= 2, '固定网格应沿用列宽')
  assert.ok(Math.abs(fixed.min - fixed.exact - 8 * 4 / 3) < 2, '最小行高加内边距，固定行高保持不变')
  assert.ok(Math.abs(fixed.size - 13 * 4 / 3) < .1, '中文子段保留原 run 字号')
  assert.match(fixed.quote || '', /Songti SC/, '中文引号应使用文档指定的东亚字体')
  await show('pptx')
  await frame.getByText('中期检查').waitFor()
  await button('下一页').click()
  await frame.getByText('工作进度').waitFor()
  // 在提供 textutil 的环境中补测 Word 97–2003 二进制原件。
  if (existsSync('/usr/bin/textutil')) {
    const legacy = execFileSync('/usr/bin/textutil', [
      '-convert', 'doc', '-format', 'txt', '-inputencoding', 'UTF-8', '-stdin', '-stdout',
    ], { input: '历史任务书\n教学进度安排' })
    await show('doc', legacy.toString('base64'))
    await frame.getByText(/教学进度安排/).waitFor()
    await page.getByText('连续阅读').waitFor()
  }
  await show('docx', btoa('broken'))
  await button('重试').waitFor()
  await show('docx')
  await frame.getByText('研究计划').waitFor()
  assert.ok([...workers].some(path => path.includes('docx-preview.worker')))
  assert.ok([...workers].some(path => path.includes('pptx.worker')))
  assert.deepEqual(errors, [])
  console.log('原件预览通过：Word 滚动页码、中文标点与缩进、组合图、中西文字距与字重、网格行距、固定列宽、签名区、续表边框、跨页表头、空白签字行、插图、链接隔离、缩放、窄屏、PPTX 翻页和异常恢复')
} finally {
  await browser?.close()
  await server.close()
}
