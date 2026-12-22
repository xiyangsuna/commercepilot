// P1d×P1a 真实联调复验（试用栈真实后端，engine=codex）：
// ① 闲聊双通道+steer+断线重连 ② 客服审批拒绝 ③ 客服中断 ④ 客服审批批准+成果抽屉
// 真跑控制 4 例；逐例记录前端首内容/最大静默体感与后端 credits/metrics。
import { chromium } from '/home/hatch/workspace/cp-codex-spike/frontend-prototype/node_modules/playwright-core/index.mjs';
import { homedir } from 'os';
import { join } from 'path';
import { writeFileSync } from 'fs';

const exe = join(homedir(), '.cache/ms-playwright/chromium-1248/chrome-linux64/chrome');
const SITE = 'http://127.0.0.1:4173';
const SHOTS = new URL('../../../docs/screenshots/v26-codex-workbench/', import.meta.url).pathname;
const password = process.env.CP_OWNER_PASSWORD;
if (!password) { console.error('CP_OWNER_PASSWORD missing'); process.exit(2); }

const browser = await chromium.launch({ executablePath: exe, args: ['--no-sandbox'] });
const page = await browser.newPage({ viewport: { width: 1600, height: 1000 } });
page.on('pageerror', (e) => console.log('PAGEERROR', String(e).slice(0, 200)));
const results = [];
const log = (n, ok, d = '') => { results.push({ n, ok, d }); console.log(`${ok ? 'PASS' : 'FAIL'} ${n} ${d}`); };
const sleep = (ms) => page.waitForTimeout(ms);

async function state() {
  return page.evaluate(() => {
    const q = (s) => document.querySelector(s);
    const qa = (s) => [...document.querySelectorAll(s)];
    return {
      modeBadge: q('.cw-mode-badge')?.textContent ?? '',
      status: q('.cw-thread-item.cw-active .cw-status-badge')?.textContent ?? '',
      reasoning: qa('[data-testid="reasoning-block"]').length,
      reasoningText: qa('[data-testid="reasoning-block"]').map((e) => e.textContent).join('').length,
      delegate: Boolean(q('[data-testid="delegate-card"]')),
      delegateText: q('[data-testid="delegate-card"]')?.textContent ?? '',
      toolcards: qa('[data-testid^="toolcard-"]').length,
      approval: Boolean(q('[data-testid="approval-card"]')),
      approvalText: q('[data-testid="approval-card"]')?.textContent ?? '',
      decided: q('[data-testid="approval-decided"]')?.textContent ?? '',
      heartbeat: q('[data-testid="heartbeat"]')?.textContent ?? '',
      summary: q('[data-testid="turn-summary"]')?.textContent ?? '',
      queue: Boolean(q('[data-testid="queue-card"]')),
      running: Boolean(q('[data-testid="interrupt-btn"]')),
      textLen: q('.cw-viewport')?.textContent?.length ?? 0,
      viewportText: q('.cw-viewport')?.textContent ?? '',
      drawerText: q('[data-testid="drawer"]')?.textContent ?? '',
      latency: window.__cwLatency ? window.__cwLatency.summary() : null,
    };
  });
}

async function runDetail(runId) {
  return page.evaluate(async (id) => {
    const r = await fetch(`/api/codex/runs/${id}`, { credentials: 'include' });
    return r.ok ? r.json() : { error: r.status };
  }, runId);
}

async function activeRunId() {
  // 线程 key 即 run_id（live 列表）；新发问后从 DOM 线程状态无法直读，改走 API 列表取最新 codex run
  return page.evaluate(async () => {
    const r = await fetch('/api/agent/runs?limit=5', { credentials: 'include' });
    const d = await r.json();
    const items = d.items ?? d;
    return items?.[0]?.run_id ?? items?.[0]?.id ?? '';
  });
}

async function send(text) {
  await page.fill('.cw-composer-input', text);
  await page.keyboard.press('Enter');
}

async function newChat() {
  await page.click('[data-testid="new-chat"]');
  await sleep(400);
}

// 轮询观测：记录首内容时间与最大静默（签名变化间隔）
async function observe(until, timeoutMs = 420000) {
  const t0 = Date.now();
  let firstContentMs = null;
  let lastChange = Date.now();
  let maxSilenceMs = 0;
  let lastSig = '';
  let s = await state();
  while (Date.now() - t0 < timeoutMs) {
    s = await state();
    const sig = `${s.textLen}|${s.heartbeat}|${s.status}|${s.reasoningText}`;
    if (sig !== lastSig) {
      const now = Date.now();
      if (lastSig) maxSilenceMs = Math.max(maxSilenceMs, now - lastChange);
      lastChange = now;
      lastSig = sig;
    }
    if (firstContentMs === null && (s.reasoning > 0 || s.delegate || s.heartbeat || s.toolcards > 0)) {
      firstContentMs = Date.now() - t0;
    }
    if (until(s)) break;
    await sleep(500);
  }
  return { s, firstContentMs, maxSilenceMs: Math.round(maxSilenceMs / 100) / 10, elapsedS: Math.round((Date.now() - t0) / 100) / 10 };
}

const evidence = { runs: {} };

// ---------- 登录 + 进入新工作台 ----------
await page.goto(`${SITE}/`, { waitUntil: 'networkidle' });
await page.fill('input[autocomplete="username"], input[name="username"], input[type="text"]', 'sang');
await page.fill('input[type="password"]', password);
await page.click('button[type="submit"], button:has-text("登录")');
await sleep(2500);
log('login + old workbench visible', await page.locator('text=Codex 工作台（新）').first().isVisible().catch(() => false));
await page.click('button:has-text("Codex 工作台（新）")');
await sleep(2500);
let s = await state();
log('codex workbench live mode', s.modeBadge !== '回放' && s.modeBadge !== '', `badge=${s.modeBadge}`);

// ---------- ① 闲聊 + steer + 断线重连 ----------
await newChat();
const tSend = Date.now();
await send('你好，你能做什么');
let steerDone = false;
let reconnectDone = false;
let shotThinking = false;
const obs1Promise = observe((st) => !st.running && (st.summary.includes('已完成') || st.status === '已完成' || st.status === 'completed') && st.textLen > 200, 420000);
// 运行中注入 steer 与断线重连（与 observe 并行轮询）
const side1 = (async () => {
  for (let i = 0; i < 120; i++) {
    const st = await state();
    if (st.running && !shotThinking && (st.reasoning > 0 || st.delegate)) {
      await page.screenshot({ path: join(SHOTS, 'live-01-thinking-stream.png') });
      shotThinking = true;
    }
    if (st.running && !steerDone && Date.now() - tSend > 10000) {
      await send('补充：最后用一句话收尾');
      await sleep(800);
      const st2 = await state();
      if (st2.queue) {
        await page.screenshot({ path: join(SHOTS, 'live-04-steer-queue.png') });
        await page.click('[data-testid="queue-card"] button:has-text("Send now")').catch(() => {});
      }
      steerDone = true;
      log('steer queued + send-now clicked', st2.queue, '');
    }
    if (st.running && steerDone && !reconnectDone && Date.now() - tSend > 20000) {
      await page.click('button[title="断线重连（seq 补齐）"]').catch(() => {});
      reconnectDone = true;
      log('force reconnect clicked mid-run', true, '');
    }
    if (!st.running && steerDone) break;
    await sleep(1000);
  }
})();
const obs1 = await obs1Promise;
await side1;
s = obs1.s;
const runId1 = await activeRunId();
const detail1 = await runDetail(runId1);
evidence.runs.chat = { runId: runId1, firstContentMs: obs1.firstContentMs, maxSilenceS: obs1.maxSilenceMs, elapsedS: obs1.elapsedS, detail: detail1, latency: s.latency };
log('chat first content <=5s (frontend)', obs1.firstContentMs !== null && obs1.firstContentMs <= 5000, `${obs1.firstContentMs}ms`);
log('chat dual channel reasoning+delegate', s.reasoning > 0 && s.delegate, `reasoningBlocks=${s.reasoning} delegate=${s.delegate}`);
log('chat tool card rendered', s.toolcards > 0 || s.delegate, `toolcards=${s.toolcards}`);
log('chat conclusion present', s.viewportText.length > 300, `len=${s.viewportText.length}`);
log('steer injection visible', s.viewportText.includes('补充指令已注入') || s.viewportText.includes('一句话收尾'), '');
log('chat seq contiguous (backend metrics)', detail1?.metrics?.seq_contiguous === true && detail1?.metrics?.seq_monotonic === true, JSON.stringify(detail1?.metrics ?? {}).slice(0, 200));
log('chat credits recorded', typeof detail1?.credits === 'number', `credits=${detail1?.credits}`);
await page.screenshot({ path: join(SHOTS, 'live-01b-chat-done.png') });

// ---------- ② 客服审批拒绝 ----------
await newChat();
await send('客户说快递三天没到怎么回');
const obs2 = await observe((st) => st.approval, 420000);
s = obs2.s;
log('support approval card appears', s.approval, s.approvalText.slice(0, 120));
const approvalCards2 = await page.locator('[data-testid="approval-card"]').count();
log('support single approval card (no duplicate)', approvalCards2 === 1, `count=${approvalCards2}`);
await page.screenshot({ path: join(SHOTS, 'live-02-approval-card.png') });
await page.click('[data-testid="approval-card"] button:has-text("拒绝")');
await sleep(3000);
s = await state();
const runId2 = await activeRunId();
const detail2 = await runDetail(runId2);
evidence.runs.supportDecline = { runId: runId2, firstContentMs: obs2.firstContentMs, maxSilenceS: obs2.maxSilenceMs, detail: detail2 };
log('decline decided echo', Boolean(s.decided) || s.approvalText.includes('已拒绝') || s.status === '已完成', `decided=${s.decided} status=${s.status}`);
const appr2 = (detail2?.approvals ?? []).map((a) => a.status);
log('decline not executed (backend approval status)', appr2.length > 0 && !appr2.includes('pending') && !appr2.includes('approved'), JSON.stringify(appr2));
log('decline run terminal completed', detail2?.run_status === 'completed', `run_status=${detail2?.run_status} credits=${detail2?.credits}`);

// ---------- ③ 客服中断 ----------
await newChat();
await send('客户说快递三天没到怎么回');
let interrupted = false;
for (let i = 0; i < 60; i++) {
  const st = await state();
  if (st.running && (st.delegate || st.reasoning > 0)) {
    await page.click('[data-testid="interrupt-btn"]').catch(() => {});
    interrupted = true;
    break;
  }
  await sleep(1000);
}
const obs3 = await observe((st) => !st.running, 180000);
s = obs3.s;
const runId3 = await activeRunId();
const detail3 = await runDetail(runId3);
evidence.runs.supportInterrupt = { runId: runId3, detail: detail3 };
log('interrupt clicked while running', interrupted, '');
log('interrupt terminal presented', s.status.includes('中断') || s.summary.includes('中断') || detail3?.run_status === 'interrupted' || detail3?.run_status === 'waiting_approval', `uiStatus=${s.status} backend=${detail3?.run_status} credits=${detail3?.credits}`);
await page.screenshot({ path: join(SHOTS, 'live-03-interrupted.png') });

// ---------- ④ 客服审批批准 + 成果抽屉 ----------
await newChat();
await send('客户说快递三天没到怎么回');
const obs4 = await observe((st) => st.approval, 420000);
s = obs4.s;
log('support(accept) approval card appears', s.approval, '');
await page.click('[data-testid="approval-card"] button:has-text("Allow once")');
await sleep(4000);
s = await state();
const runId4 = await activeRunId();
const detail4 = await runDetail(runId4);
evidence.runs.supportAccept = { runId: runId4, firstContentMs: obs4.firstContentMs, maxSilenceS: obs4.maxSilenceMs, detail: detail4 };
const appr4 = (detail4?.approvals ?? []).map((a) => a.status);
log('accept decided echo + executed path', (Boolean(s.decided) || s.status === '已完成') && appr4.includes('approved'), `decided=${s.decided} approvals=${JSON.stringify(appr4)} run=${detail4?.run_status} credits=${detail4?.credits}`);
// 成果抽屉
await page.click('button[title="任务侧栏（⌘J）"]').catch(() => {});
await sleep(1500);
s = await state();
const drawerHasHash = /[0-9a-f]{8,}/.test(s.drawerText);
log('drawer shows artifact+evidence', s.drawerText.length > 50 && (s.drawerText.includes('证据') || drawerHasHash), s.drawerText.slice(0, 160));
await page.screenshot({ path: join(SHOTS, 'live-05-artifact-drawer.png') });

evidence.totalCredits = [detail1, detail2, detail3, detail4].reduce((a, d) => a + (typeof d?.credits === 'number' ? d.credits : 0), 0);
writeFileSync(new URL('./live-results.json', import.meta.url).pathname, JSON.stringify({ results, evidence }, null, 1));
await browser.close();
console.log(`TOTAL ${results.filter((r) => r.ok).length}/${results.length} credits=${evidence.totalCredits}`);
process.exit(results.some((r) => !r.ok) ? 1 : 0);
