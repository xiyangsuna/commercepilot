import { chromium } from '/home/hatch/workspace/cp-codex-spike/frontend-prototype/node_modules/playwright-core/index.mjs';
import { homedir } from 'os';
import { join } from 'path';
const exe = join(homedir(), '.cache/ms-playwright/chromium-1248/chrome-linux64/chrome');
const SITE = 'http://127.0.0.1:19081';
const browser = await chromium.launch({ executablePath: exe, args: ['--no-sandbox'] });
const page = await browser.newPage({ viewport: { width: 1600, height: 1000 } });
page.on('console', (m) => { if (m.type() === 'error') console.log('CONSOLE', m.text().slice(0, 220)); });
page.on('pageerror', (e) => console.log('PAGEERROR', String(e).slice(0, 220)));
await page.goto(`${SITE}/`, { waitUntil: 'networkidle' });
await page.fill('input[autocomplete="username"], input[name="username"], input[type="text"]', 'sang').catch(() => {});
await page.fill('input[type="password"]', 'mock-pass').catch(() => {});
await page.click('button[type="submit"], button:has-text("登录")').catch(() => {});
await page.waitForTimeout(1200);
await page.goto(`${SITE}/?cwmode=live#codex-workbench`, { waitUntil: 'networkidle' });
await page.waitForTimeout(800);
console.log('BODY:', (await page.evaluate(() => document.body.textContent)).slice(0, 400));
await page.screenshot({ path: '/tmp/probe-entry.png' });
await page.click('[data-testid="new-chat"]');
await page.fill('.cw-composer-input', '猫砂现在值不值得做');
await page.keyboard.press('Enter');
for (let i = 0; i < 10; i++) {
  await page.waitForTimeout(3000);
  const info = await page.evaluate(() => ({
    approval: Boolean(document.querySelector('[data-testid="approval-card"]')),
    summary: document.querySelector('[data-testid="turn-summary"]')?.textContent ?? '',
    heartbeat: document.querySelector('[data-testid="heartbeat"]')?.textContent ?? '',
    status: document.querySelector('.cw-thread-item.cw-active .cw-status-badge')?.textContent ?? '',
    textLen: document.querySelector('.cw-viewport')?.textContent?.length ?? 0,
  }));
  console.log(`t+${(i + 1) * 3}s`, JSON.stringify(info));
  if (info.approval) break;
}
await page.screenshot({ path: '/tmp/probe-live.png' });
await browser.close();
