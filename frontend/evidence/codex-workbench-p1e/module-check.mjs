// P1e 对照清单核对：21 模块逐项点通（主区模块页出现且无页面错误）。
import { chromium } from '/home/hatch/workspace/cp-codex-spike/frontend-prototype/node_modules/playwright-core/index.mjs';
import { homedir } from 'os';
import { join } from 'path';
const exe = join(homedir(), '.cache/ms-playwright/chromium-1248/chrome-linux64/chrome');
const password = process.env.CP_OWNER_PASSWORD;
const MODULES = ['today','notifications','selection','listing','products','imports','orders','aftersale','inventory','shipments','customers','reviews','support','marketing','hotspots','alerts','review','exports','activity','team'];
const browser = await chromium.launch({ executablePath: exe, args: ['--no-sandbox'] });
const page = await browser.newPage({ viewport: { width: 1600, height: 1000 } });
let pageErrors = [];
page.on('pageerror', (e) => pageErrors.push(String(e).slice(0, 160)));
await page.goto('http://127.0.0.1:4173/#codex-workbench', { waitUntil: 'networkidle' });
await page.fill('input[autocomplete="username"], input[name="username"], input[type="text"]', 'sang');
await page.fill('input[type="password"]', password);
await page.click('button[type="submit"], button:has-text("登录")');
await page.waitForTimeout(3500);
let pass = 0;
for (const key of MODULES) {
  pageErrors = [];
  await page.click(`[data-testid="module-${key}"]`);
  await page.waitForTimeout(2200);
  const pane = await page.locator('[data-testid="module-pane"]').count();
  const bodyText = await page.locator('.cw-module-body').innerText().catch(() => '');
  const ok = pane === 1 && bodyText.trim().length > 20 && pageErrors.length === 0;
  if (ok) pass += 1;
  console.log(`${ok ? 'PASS' : 'FAIL'} ${key} chars=${bodyText.trim().length} errors=${pageErrors.join(';')}`);
}
console.log(`TOTAL ${pass}/${MODULES.length}`);
await browser.close();
