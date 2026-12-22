// 零 credits 复验：重开已完成线程（事件回放）→ 终态后无「重连中」误报、
// 成果抽屉草稿状态以审批为准；断线重连按钮补齐无重复。
import { chromium } from '/home/hatch/workspace/cp-codex-spike/frontend-prototype/node_modules/playwright-core/index.mjs';
import { homedir } from 'os';
import { join } from 'path';
import { writeFileSync } from 'fs';
const exe = join(homedir(), '.cache/ms-playwright/chromium-1248/chrome-linux64/chrome');
const SITE = 'http://127.0.0.1:4173';
const SHOTS = new URL('../../../docs/screenshots/v26-codex-workbench/', import.meta.url).pathname;
const password = process.env.CP_OWNER_PASSWORD;
if (!password) { console.error('missing'); process.exit(2); }
const browser = await chromium.launch({ executablePath: exe, args: ['--no-sandbox'] });
const page = await browser.newPage({ viewport: { width: 1600, height: 1000 } });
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
// 打开批准例线程（快递 + 已完成 + 4.52cr）
const threads = page.locator('.cw-thread-item');
let clicked = false;
for (let i = 0; i < await threads.count(); i++) {
  const txt = await threads.nth(i).innerText().catch(() => '');
  if (txt.includes('快递') && txt.includes('4.52')) { await threads.nth(i).click(); clicked = true; break; }
}
log('accept thread reopened', clicked, '');
await sleep(6000);
const st1 = await page.evaluate(() => ({
  body: document.body.textContent ?? '',
  drawer: document.querySelector('[data-testid="drawer"]')?.textContent ?? '',
  cards: document.querySelectorAll('[data-testid="approval-card"]').length,
  decided: document.querySelectorAll('[data-testid="approval-decided"]').length,
  userBubbles: [...document.querySelectorAll('.cw-viewport *')].filter((e) => e.children.length === 0 && e.textContent === '客户说快递三天没到怎么回').length,
}));
log('no reconnecting false-alarm after terminal', !st1.body.includes('正在重连补齐'), '');
log('drawer artifact status from approval (approved)', st1.drawer.includes('approved') && !st1.drawer.includes('not_required'), st1.drawer.slice(0, 120));
log('approval cards decided echo replayed', st1.decided >= 2, `cards=${st1.cards} decided=${st1.decided}`);
log('no duplicate user bubble on replay', st1.userBubbles <= 1, `bubbles=${st1.userBubbles}`);
await page.screenshot({ path: join(SHOTS, 'live-05-artifact-drawer.png') });
// 断线重连：终态线程重连后事件不重复（卡片数不变）
await page.click('button[title="断线重连（seq 补齐）"]').catch(() => {});
await sleep(4000);
const st2 = await page.evaluate(() => ({
  cards: document.querySelectorAll('[data-testid="approval-card"]').length,
  body: document.body.textContent ?? '',
}));
log('reconnect no duplicate cards', st2.cards === st1.cards, `before=${st1.cards} after=${st2.cards}`);
writeFileSync(new URL('./live-recheck-results.json', import.meta.url).pathname, JSON.stringify(results, null, 1));
await browser.close();
console.log(`TOTAL ${results.filter((r) => r.ok).length}/${results.length}`);
process.exit(results.some((r) => !r.ok) ? 1 : 0);
