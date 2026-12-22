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
from docx.oxml import OxmlElement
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
                      blank_row=encode(signature_table(50)), blank_end=encode(signature_table(44)))))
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
  console.log('原件预览通过：Word 滚动页码、分页、跨页表头、空白签字行、插图、链接隔离、缩放、窄屏、PPTX 翻页和异常恢复')
} finally {
  await browser?.close()
  await server.close()
}
