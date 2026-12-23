// 用全新 Vite 缓存验证首次打开和登录时的懒加载。所有 API 都在浏览器中拦截。
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { mkdtemp, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { chromium } from 'playwright-core'
import { createServer } from 'vite'

const cacheDir = await mkdtemp(join(tmpdir(), 'login-vite-'))
const server = await createServer({
  cacheDir,
  server: { host: '127.0.0.1', port: 0, hmr: false },
})
let browser
try {
  await server.listen()
  const origin = server.resolvedUrls.local[0]
  browser = await chromium.launch({ executablePath: process.env.CHROMIUM_BINARY })
  const page = await browser.newPage()
  page.setDefaultTimeout(12_000)
  const errors = []
  const logins = []
  const user = { id: 1, username: 'test-student', role: 'STUDENT', real_name: '测试学生', must_change_password: true }
  page.on('pageerror', error => errors.push(error.message))
  page.on('response', response => {
    if (!response.ok() && response.status() >= 400) errors.push([response.status(), response.url()])
  })
  await page.route('**/api/v1/**', route => {
    const request = route.request()
    const path = new URL(request.url()).pathname
    let data = {}
    if (path.endsWith('/config/public')) data = { academic_year: '2031-2032', ai_defense_enabled: false }
    if (path.endsWith('/auth/profile')) data = user
    if (path.endsWith('/notifications')) data = { items: [], unread: 0 }
    if (path.endsWith('/auth/login')) {
      logins.push(request.postDataJSON())
      data = { user, access_token: 'test.' + Buffer.from(JSON.stringify({ sub: '1', exp: 4e9 })).toString('base64url') + '.test' }
    }
    return route.fulfill({ json: { code: 0, data } })
  })

  await page.goto(origin)
  await page.waitForURL(new URL('login', origin).href)
  const account = page.getByLabel('账号', { exact: true })
  const password = page.getByLabel('密码', { exact: true })
  assert.equal(await account.inputValue(), '')
  assert.equal(await password.inputValue(), '')
  assert.equal(await page.getByRole('tab').count(), 0)
  assert.equal(logins.length, 0)
  await page.getByRole('button', { name: '忘记密码' }).click()
  await page.getByRole('button', { name: '返回登录' }).click()
  await page.setViewportSize({ width: 375, height: 812 })
  await page.goto(new URL('student/progress', origin).href)
  await page.waitForURL(url => url.pathname === '/login' && url.searchParams.get('redirect') === '/student/progress')
  await account.waitFor()
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth))
  const secret = randomUUID()
  await account.fill(user.username)
  await password.fill(secret)
  await page.getByText('记住账号', { exact: true }).click()
  await password.press('Enter')
  await page.waitForURL('**/profile?tab=password&from=login')
  await page.locator('.main-area').waitFor()
  assert.deepEqual(logins, [{ username: user.username, password: secret }])
  const storage = await page.evaluate(() => ({ ...localStorage }))
  assert.equal(storage.remember_username, user.username)
  assert.equal(JSON.stringify(storage).includes(secret), false)
  assert.deepEqual(errors, [])
  console.log('登录验收通过，覆盖空表单、帮助、受保护链接、窄屏、初始密码及首次路由加载')
} finally {
  await browser?.close()
  await server.close()
  await rm(cacheDir, { recursive: true, force: true })
}
