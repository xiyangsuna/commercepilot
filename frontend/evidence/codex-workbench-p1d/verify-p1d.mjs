// P1d 验收实测脚本（Playwright 真实渲染）：
// ① 回放模式全流程 + 截图 6 张；② live mock 模式：发问→思考双通道→工具卡→steer→断线补齐→审批→结论→抽屉；
// ③ interrupt 实测；④ 渲染延迟探针读数；⑤ 旧工作台冒烟。
import { chromium } from '/home/hatch/workspace/cp-codex-spike/frontend-prototype/node_modules/playwright-core/index.mjs';
import { homedir } from 'os';
import { join } from 'path';
import { mkdirSync, writeFileSync } from 'fs';

const exe = join(homedir(), '.cache/ms-playwright/chromium-1248/chrome-linux64/chrome');
const SITE = 'http://127.0.0.1:19081';
const SHOTS = new URL('../../../docs/screenshots/v26-codex-workbench/', import.meta.url).pathname;
mkdirSync(SHOTS, { recursive: true });
const results = [];
const log = (name, ok, detail = '') => { results.push({ name, ok, detail }); console.log(`${ok ? 'PASS' : 'FAIL'} ${name} ${detail}`); };

const browser = await chromium.launch({ executablePath: exe, args: ['--no-sandbox'] });
const page = await browser.newPage({ viewport: { width: 1600, height: 1000 } });
page.on('pageerror', (e) => console.log('PAGEERROR', String(e).slice(0, 200)));

// 登录（mock 后端）
await page.goto(`${SITE}/`, { waitUntil: 'networkidle' });
await page.fill('input[autocomplete="username"], input[name="username"], input[type="text"]', 'sang').catch(() => {});
await page.fill('input[type="password"]', 'mock-pass').catch(() => {});
await page.click('button[type="submit"], button:has-text("登录")').catch(() => {});
await page.waitForTimeout(1500);
log('login', await page.locator('text=Codex 工作台（新）').first().isVisible().catch(() => false));

// ---- 回放模式：seek 定格截图 ----
async function gotoCw(qs) {
  await page.goto(`${SITE}/?${qs}#codex-workbench`, { waitUntil: 'networkidle' });
  await page.waitForTimeout(900);
}
await gotoCw('cwmode=replay&cwseek=311&cwview=main');
await page.evaluate(() => document.querySelector('.cw-viewport')?.scrollTo(0, 0));
await page.waitForTimeout(400);
await page.screenshot({ path: join(SHOTS, '01-main-overview.png') });
log('shot01 main', await page.locator('[data-testid="delegate-card"]').isVisible().catch(() => false));

await gotoCw('cwmode=replay&cwseek=311&cwview=expanded');
await page.evaluate(() => document.querySelector('.cw-viewport')?.scrollTo(0, 130));
await page.waitForTimeout(400);
await page.screenshot({ path: join(SHOTS, '02-reasoning-tool-expanded.png') });
log('shot02 expanded', await page.locator('.cw-qthink-line').first().isVisible().catch(() => false));

await gotoCw('cwmode=replay&cwseek=311&cwview=approval');
const ap = page.locator('[data-testid="approval-card"]');
await ap.scrollIntoViewIfNeeded().catch(() => {});
await page.waitForTimeout(300);
await ap.screenshot({ path: join(SHOTS, '03-approval-card.png') }).catch(async () => { await page.screenshot({ path: join(SHOTS, '03-approval-card.png') }); });
log('shot03 approval', await ap.isVisible().catch(() => false));
// 审批三档实测（回放）：点 Allow once
await page.click('[data-testid="approval-card"] button:has-text("Allow once")');
await page.waitForTimeout(500);
log('approval decide (replay)', await page.locator('[data-testid="approval-decided"]').isVisible().catch(() => false));

await gotoCw('cwmode=replay&cwseek=311&cwview=drawer');
await page.waitForTimeout(300);
await page.screenshot({ path: join(SHOTS, '04-artifact-drawer.png') });
log('shot04 drawer', await page.locator('[data-testid="drawer"] .cw-ev-row').first().isVisible().catch(() => false));

await gotoCw('cwmode=replay&cwseek=311&cwview=model');
await page.waitForTimeout(300);
await page.screenshot({ path: join(SHOTS, '05-model-selector.png') });
log('shot05 model', await page.locator('.cw-model-menu').isVisible().catch(() => false));
const disabledCount = await page.locator('.cw-model-item:disabled').count();
log('model 待接入禁用 x4', disabledCount === 4, `disabled=${disabledCount}`);

// steer 队列截图 + 注入实测（回放运行中）
await gotoCw('cwmode=replay&cwview=queue&cwpause=1');
await page.waitForTimeout(600);
await page.screenshot({ path: join(SHOTS, '06-steer-queue.png') });
log('shot06 queue', await page.locator('[data-testid="queue-card"]').isVisible().catch(() => false));
// 点 Send now 验证注入（回放：1.2s 后注入）
await page.click('[data-testid="queue-card"] button:has-text("Send now")');
await page.waitForTimeout(2500);
log('steer injected (replay)', await page.locator('text=补充指令已注入当前运行').first().isVisible().catch(() => false));

// 渲染延迟探针（回放倍速播放）
await gotoCw('cwmode=replay&cwspeed=60');
await page.waitForTimeout(9000);
const latency = await page.evaluate(() => window.__cwLatency?.summary());
log('render latency probe', Boolean(latency && latency.count > 20), JSON.stringify(latency));
const summaryText = await page.locator('[data-testid="turn-summary"]').innerText().catch(() => '');
log('turn summary metrics', summaryText.includes('最大静默'), summaryText);

// ---- live mock 模式全流程 ----
await gotoCw('cwmode=live');
await page.click('[data-testid="new-chat"]');
await page.waitForTimeout(300);
await page.fill('.cw-composer-input', '猫砂现在值不值得做');
await page.keyboard.press('Enter');
await page.waitForTimeout(2500);
log('live reasoning streaming', await page.locator('[data-testid="reasoning-block"]').first().isVisible().catch(() => false));
log('live delegate card', await page.locator('[data-testid="delegate-card"]').isVisible().catch(() => false));
// 运行中 steer：发补充 → 队列 → Send now
await page.fill('.cw-composer-input', '补充：目标平台为淘宝');
await page.keyboard.press('Enter');
await page.waitForTimeout(400);
log('live steer queued', await page.locator('[data-testid="queue-card"]').isVisible().catch(() => false));
await page.click('[data-testid="queue-card"] button:has-text("Send now")');
await page.waitForTimeout(1200);
log('live steer injected', await page.locator('text=补充指令已注入当前运行').first().isVisible().catch(() => false));
// 断线重连补齐
await page.click('button[title="断线重连（seq 补齐）"]');
await page.waitForTimeout(1500);
log('live reconnect', await page.locator('[data-testid="delegate-card"]').isVisible().catch(() => false));
// 等待结论与审批
await page.waitForSelector('[data-testid="approval-card"]', { timeout: 30000 }).catch(() => {});
log('live approval card', await page.locator('[data-testid="approval-card"]').isVisible().catch(() => false));
await page.locator('[data-testid="approval-card"]').scrollIntoViewIfNeeded().catch(() => {});
await page.click('[data-testid="approval-card"] button:has-text("Allow for session")');
await page.waitForTimeout(800);
log('live approval decided via API', await page.locator('[data-testid="approval-decided"]').isVisible().catch(() => false));
// interrupt 实测：新一轮
await page.click('[data-testid="new-chat"]');
await page.waitForTimeout(200);
await page.fill('.cw-composer-input', '猫砂现在值不值得做');
await page.keyboard.press('Enter');
await page.waitForTimeout(1800);
await page.click('[data-testid="interrupt-btn"]').catch(() => {});
await page.waitForTimeout(600);
log('live interrupt', await page.locator('text=已中断本轮运行').first().isVisible().catch(() => false));

// ---- 旧工作台冒烟 ----
await page.goto(`${SITE}/#agent`, { waitUntil: 'networkidle' });
await page.waitForTimeout(1200);
log('old workbench smoke', await page.locator('text=Codex 工作台（新）').first().isVisible().catch(() => false));

await browser.close();
writeFileSync(new URL('./verify-results.json', import.meta.url).pathname, JSON.stringify({ at: new Date().toISOString(), latency, results }, null, 2));
const failed = results.filter((r) => !r.ok);
console.log(`\nTOTAL ${results.length - failed.length}/${results.length} PASS`);
process.exit(failed.length ? 1 : 0);
