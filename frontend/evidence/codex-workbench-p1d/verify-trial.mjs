// 试用栈验收：真实后端登录 → 旧工作台冒烟 → Codex 新路由（回放模式，P1a 未部署）→ 浅色主题截图。
import { chromium } from '/home/hatch/workspace/cp-codex-spike/frontend-prototype/node_modules/playwright-core/index.mjs';
import { homedir } from 'os';
import { join } from 'path';

const exe = join(homedir(), '.cache/ms-playwright/chromium-1248/chrome-linux64/chrome');
const SITE = 'http://127.0.0.1:4173';
const SHOTS = new URL('../../../docs/screenshots/v26-codex-workbench/', import.meta.url).pathname;
const password = process.env.CP_OWNER_PASSWORD;
if (!password) { console.error('CP_OWNER_PASSWORD missing'); process.exit(2); }

const browser = await chromium.launch({ executablePath: exe, args: ['--no-sandbox'] });
const page = await browser.newPage({ viewport: { width: 1600, height: 1000 } });
const results = [];
const log = (n, ok, d = '') => { results.push({ n, ok }); console.log(`${ok ? 'PASS' : 'FAIL'} ${n} ${d}`); };

await page.goto(`${SITE}/`, { waitUntil: 'networkidle' });
await page.fill('input[autocomplete="username"], input[name="username"], input[type="text"]', 'sang');
await page.fill('input[type="password"]', password);
await page.click('button[type="submit"], button:has-text("登录")');
await page.waitForTimeout(2500);
log('trial login + old workbench', await page.locator('text=Codex 工作台（新）').first().isVisible().catch(() => false));
await page.screenshot({ path: join(SHOTS, '07-trial-old-workbench.png') });

await page.click('button:has-text("Codex 工作台（新）")');
await page.waitForTimeout(1500);
log('trial codex route opens', await page.locator('[data-testid="new-chat"]').isVisible().catch(() => false));
const modeBadge = await page.locator('.cw-mode-badge').innerText().catch(() => '');
log('trial mode badge (replay expected, P1a pending)', modeBadge === '回放', modeBadge);
await page.waitForTimeout(6000);
log('trial replay delegate card', await page.locator('[data-testid="delegate-card"]').isVisible().catch(() => false));
await page.screenshot({ path: join(SHOTS, '08-trial-codex-workbench.png') });

// 浅色主题
await page.click('button[title="切换主题"]');
await page.waitForTimeout(600);
await page.screenshot({ path: join(SHOTS, '09-light-theme.png') });
log('light theme renders', await page.locator('.cw-root[data-theme="light"]').isVisible().catch(() => false));

// 返回旧工作台
await page.click('button:has-text("返回旧工作台")');
await page.waitForTimeout(1200);
log('back to old workbench', await page.locator('text=Codex 工作台（新）').first().isVisible().catch(() => false));

await browser.close();
console.log(`TOTAL ${results.filter((r) => r.ok).length}/${results.length}`);
process.exit(results.some((r) => !r.ok) ? 1 : 0);
