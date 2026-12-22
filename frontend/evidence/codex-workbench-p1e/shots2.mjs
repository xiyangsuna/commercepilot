// P1e 追加截图：对话框内审批卡（友好草稿）/ 成果抽屉 / 审批模式选择器。
import { chromium } from '/home/hatch/workspace/cp-codex-spike/frontend-prototype/node_modules/playwright-core/index.mjs';
import { homedir } from 'os';
import { join } from 'path';
const exe = join(homedir(), '.cache/ms-playwright/chromium-1248/chrome-linux64/chrome');
const SHOTS = new URL('../../../docs/screenshots/v27-p1e-integration/', import.meta.url).pathname;
const password = process.env.CP_OWNER_PASSWORD;
const browser = await chromium.launch({ executablePath: exe, args: ['--no-sandbox'] });
const page = await browser.newPage({ viewport: { width: 1600, height: 1000 } });
page.on('pageerror', (e) => console.log('PAGEERROR', String(e).slice(0, 160)));
page.on('dialog', (d) => d.dismiss());
await page.goto('http://127.0.0.1:4173/#codex-workbench', { waitUntil: 'networkidle' });
await page.fill('input[autocomplete="username"], input[name="username"], input[type="text"]', 'sang');
await page.fill('input[type="password"]', password);
await page.click('button[type="submit"], button:has-text("登录")');
await page.waitForTimeout(4000);
console.log('MODE_SELECTOR:', await page.locator('[data-testid="approval-mode"] select').inputValue().catch(() => 'missing'));
const threads = page.locator('.cw-thread-item');
let clicked = false;
for (let i = 0; i < await threads.count(); i++) {
  const txt = await threads.nth(i).innerText().catch(() => '');
  if (txt.includes('划痕')) { await threads.nth(i).click(); clicked = true; break; }
}
console.log('THREAD_CLICKED:', clicked);
await page.waitForTimeout(5000);
const card = page.locator('[data-testid="approval-card"]');
console.log('APPROVAL_CARDS:', await card.count());
const bodyText = await page.locator('.cw-viewport').innerText().catch(() => '');
console.log('RAW_JSON_IN_VIEWPORT:', /"draft_text"|"based_on_evidence_ids"/.test(bodyText));
await page.screenshot({ path: join(SHOTS, '04-approval-in-dialog.png') });
const drawerText = await page.locator('[data-testid="drawer"]').innerText().catch(() => '');
console.log('DRAWER_HEAD:', drawerText.replace(/\n/g, ' | ').slice(0, 300));
await page.screenshot({ path: join(SHOTS, '05-artifact-drawer-friendly.png') });
await browser.close();
