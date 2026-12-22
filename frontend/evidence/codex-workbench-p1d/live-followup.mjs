// 跟进验证（零新 credits）：打开拒绝例线程 → 第二张 elicitation 卡拒绝 → 终态；
// 旧工作台冒烟（默认引擎跑一例）；截图复核用。
import { chromium } from '/home/hatch/workspace/cp-codex-spike/frontend-prototype/node_modules/playwright-core/index.mjs';
import { homedir } from 'os';
import { join } from 'path';
import { writeFileSync } from 'fs';

const exe = join(homedir(), '.cache/ms-playwright/chromium-1248/chrome-linux64/chrome');
const SITE = 'http://127.0.0.1:4173';
const SHOTS = new URL('../../../docs/screenshots/v26-codex-workbench/', import.meta.url).pathname;
const password = process.env.CP_OWNER_PASSWORD;
if (!password) { console.error('CP_OWNER_PASSWORD missing'); process.exit(2); }
const DECLINE_RUN = 'run_9fa59410dfee4ac8';

const browser = await chromium.launch({ executablePath: exe, args: ['--no-sandbox'] });
const page = await browser.newPage({ viewport: { width: 1600, height: 1000 } });
page.on('pageerror', (e) => console.log('PAGEERROR', String(e).slice(0, 200)));
const results = [];
const log = (n, ok, d = '') => { results.push({ n, ok, d }); console.log(`${ok ? 'PASS' : 'FAIL'} ${n} ${d}`); };
const sleep = (ms) => page.waitForTimeout(ms);

await page.goto(`${SITE}/`, { waitUntil: 'networkidle' });
await page.fill('input[autocomplete="username"], input[name="username"], input[type="text"]', 'sang');
await page.fill('input[type="password"]', password);
await page.click('button[type="submit"], button:has-text("登录")');
await sleep(2500);
await page.click('button:has-text("Codex 工作台（新）")');
await sleep(3000);

// 线程列表按 run 顺序：找到拒绝例线程（标题含快递且状态待审批的第一个）
const threads = page.locator('.cw-thread-item');
const n = await threads.count();
let clicked = false;
for (let i = 0; i < n; i++) {
  const txt = await threads.nth(i).innerText().catch(() => '');
  if (txt.includes('快递') && txt.includes('待审批')) { await threads.nth(i).click(); clicked = true; break; }
}
log('decline thread reopened', clicked, `threads=${n}`);
await sleep(4000);
const cards = page.locator('[data-testid="approval-card"]');
const cardTexts = [];
for (let i = 0; i < await cards.count(); i++) cardTexts.push(await cards.nth(i).innerText().catch(() => ''));
log('second elicitation card visible', cardTexts.some((t) => t.includes('工具执行放行') && t.includes('待审批')), cardTexts.map((t) => t.slice(0, 40)).join(' | '));
await page.screenshot({ path: join(SHOTS, 'live-02b-decline-thread.png') });
for (let i = 0; i < await cards.count(); i++) {
  const txt = await cards.nth(i).innerText().catch(() => '');
  if (txt.includes('工具执行放行') && txt.includes('待审批')) { await cards.nth(i).locator('button:has-text("拒绝")').click(); break; }
}
await sleep(6000);
const detail = await page.evaluate(async (id) => {
  const r = await fetch(`/api/codex/runs/${id}`, { credentials: 'include' });
  return r.ok ? r.json() : { error: r.status };
}, DECLINE_RUN);
const status = await page.locator('.cw-thread-item.cw-active .cw-status-badge').innerText().catch(() => '');
log('decline run reaches terminal after elicitation decline', ['completed', 'failed', 'interrupted'].includes(detail?.run_status), `backend=${detail?.run_status} ui=${status} approvals=${JSON.stringify((detail?.approvals ?? []).map((a) => a.status))}`);
await page.screenshot({ path: join(SHOTS, 'live-02c-decline-terminal.png') });

// ---------- 旧工作台冒烟：默认引擎跑一例 ----------
await page.click('button:has-text("返回旧工作台")');
await sleep(2500);
log('old workbench opens', await page.locator('text=Codex 工作台（新）').first().isVisible().catch(() => false));
await page.screenshot({ path: join(SHOTS, 'live-06-old-workbench.png') });
// 旧工作台发问：找输入框发送闲聊例
const input = page.locator('textarea:visible').first();
const hasInput = await input.isVisible().catch(() => false);
if (hasInput) {
  await input.fill('你好，你能做什么');
  await page.keyboard.press('Enter');
  let done = false;
  for (let i = 0; i < 40; i++) {
    await sleep(5000);
    const body = await page.evaluate(() => document.body.textContent ?? '');
    if (body.includes('已完成') || body.includes('结论')) { done = true; break; }
  }
  log('old workbench default-engine run completes', done, '');
  await page.screenshot({ path: join(SHOTS, 'live-06b-old-workbench-run.png') });
} else {
  log('old workbench default-engine run completes', false, 'no visible textarea');
}

writeFileSync(new URL('./live-followup-results.json', import.meta.url).pathname, JSON.stringify({ results, detail }, null, 1));
await browser.close();
console.log(`TOTAL ${results.filter((r) => r.ok).length}/${results.length}`);
process.exit(results.some((r) => !r.ok) ? 1 : 0);
