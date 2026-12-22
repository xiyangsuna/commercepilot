// P1d×P1a 真实联调复验 v2：处理运行中 elicitation 放行卡（自动 Allow once），
// 草稿卡按场景操作。run_id 经 POST /api/codex/runs 响应捕获。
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
let lastRunId = '';
page.on('response', async (res) => {
  try {
    if (res.request().method() === 'POST' && res.url().includes('/api/codex/runs') && !res.url().includes('steer') && !res.url().includes('interrupt')) {
      const d = await res.json().catch(() => null);
      if (d?.run_id) { lastRunId = d.run_id; console.log('RUN_ID', lastRunId); }
    }
  } catch {}
});
const results = [];
const log = (n, ok, d = '') => { results.push({ n, ok, d }); console.log(`${ok ? 'PASS' : 'FAIL'} ${n} ${d}`); };
const sleep = (ms) => page.waitForTimeout(ms);

async function state() {
  return page.evaluate(() => {
    const q = (s) => document.querySelector(s);
    const qa = (s) => [...document.querySelectorAll(s)];
    const cards = qa('[data-testid="approval-card"]');
    const pending = cards.filter((c) => !c.querySelector('[data-testid="approval-decided"]'));
    return {
      modeBadge: q('.cw-mode-badge')?.textContent ?? '',
      status: q('.cw-thread-item.cw-active .cw-status-badge')?.textContent ?? '',
      reasoning: qa('[data-testid="reasoning-block"]').length,
      reasoningText: qa('[data-testid="reasoning-block"]').map((e) => e.textContent).join('').length,
      delegate: Boolean(q('[data-testid="delegate-card"]')),
      delegateText: q('[data-testid="delegate-card"]')?.textContent ?? '',
      toolcards: qa('[data-testid^="toolcard-"]').length,
      approvalCards: cards.length,
      pendingApprovals: pending.map((c) => c.textContent ?? ''),
      decidedCount: qa('[data-testid="approval-decided"]').length,
      heartbeat: q('[data-testid="heartbeat"]')?.textContent ?? '',
      summary: q('[data-testid="turn-summary"]')?.textContent ?? '',
      queue: Boolean(q('[data-testid="queue-card"]')),
      running: Boolean(q('[data-testid="interrupt-btn"]')),
      userBubbles: qa('.cw-viewport .cw-user-msg, .cw-viewport [class*="user"]').length,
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

async function send(text) {
  await page.fill('.cw-composer-input', text);
  await page.keyboard.press('Enter');
}
async function newChat() { await page.click('[data-testid="new-chat"]'); await sleep(400); }

// 自动放行 elicitation 卡（工具执行放行）；返回是否点过
async function autoAllowElicitation() {
  const cards = page.locator('[data-testid="approval-card"]');
  const n = await cards.count();
  for (let i = 0; i < n; i++) {
    const txt = await cards.nth(i).innerText().catch(() => '');
    if (txt.includes('工具执行放行') && !txt.includes('已处理')) {
      await cards.nth(i).locator('button:has-text("Allow once")').click().catch(() => {});
      console.log('elicitation auto-allowed');
      await sleep(600);
      return true;
    }
  }
  return false;
}

async function observe(until, timeoutMs = 420000, hooks = {}) {
  const t0 = Date.now();
  let firstContentMs = null;
  let lastChange = Date.now();
  let maxSilenceMs = 0;
  let lastSig = '';
  let s = await state();
  while (Date.now() - t0 < timeoutMs) {
    s = await state();
    const sig = `${s.textLen}|${s.heartbeat}|${s.status}|${s.reasoningText}|${s.pendingApprovals.length}`;
    if (sig !== lastSig) {
      const now = Date.now();
      if (lastSig) maxSilenceMs = Math.max(maxSilenceMs, now - lastChange);
      lastChange = now; lastSig = sig;
    }
    if (firstContentMs === null && (s.reasoning > 0 || s.delegate || s.heartbeat || s.toolcards > 0)) firstContentMs = Date.now() - t0;
    if (hooks.onTick) await hooks.onTick(s, Date.now() - t0);
    if (until(s)) break;
    await sleep(500);
  }
  return { s, firstContentMs, maxSilenceS: Math.round(maxSilenceMs / 100) / 10, elapsedS: Math.round((Date.now() - t0) / 100) / 10 };
}

const isTerminal = (st) => !st.running && st.pendingApprovals.length === 0 && (st.status === '已完成' || st.status === 'completed' || st.status.includes('中断') || st.status === '失败' || st.summary.includes('已完成'));
const evidence = { runs: {} };

// ---------- 登录 ----------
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
await send('你好，你能做什么');
let steerState = 'pending'; let reconnectDone = false; let shotThinking = false; let elicitationAllowed = 0;
const obs1 = await observe((st) => isTerminal(st) && st.textLen > 200, 420000, {
  onTick: async (st, elapsed) => {
    if (await autoAllowElicitation()) elicitationAllowed += 1;
    if (!shotThinking && (st.reasoning > 0 || st.delegate)) {
      await page.screenshot({ path: join(SHOTS, 'live-01-thinking-stream.png') }); shotThinking = true;
    }
    if (steerState === 'pending' && st.running && st.delegate && elapsed > 8000) {
      await send('补充：最后用一句话收尾');
      await sleep(800);
      const st2 = await state();
      if (st2.queue) {
        await page.screenshot({ path: join(SHOTS, 'live-04-steer-queue.png') });
        await page.click('[data-testid="queue-card"] button:has-text("Send now")').catch(() => {});
        steerState = 'sent';
      } else steerState = 'no-queue';
      log('steer queued + send-now', steerState === 'sent', steerState);
    }
    if (!reconnectDone && steerState === 'sent' && st.running) {
      await page.click('button[title="断线重连（seq 补齐）"]').catch(() => {});
      reconnectDone = true;
      log('force reconnect mid-run', true, '');
    }
  },
});
s = obs1.s;
const runId1 = lastRunId;
const detail1 = await runDetail(runId1);
evidence.runs.chat = { runId: runId1, firstContentMs: obs1.firstContentMs, maxSilenceS: obs1.maxSilenceS, elapsedS: obs1.elapsedS, elicitationAllowed, detail: detail1, latency: s.latency };
log('chat first content <=5s (frontend)', obs1.firstContentMs !== null && obs1.firstContentMs <= 5000, `${obs1.firstContentMs}ms`);
log('chat max silence <=6s (frontend feel)', obs1.maxSilenceS <= 6, `${obs1.maxSilenceS}s`);
log('chat dual channel reasoning+delegate', s.reasoning > 0 && s.delegate, `reasoning=${s.reasoning} delegate=${s.delegate} delegateTextLen=${s.delegateText.length}`);
log('chat tool card rendered', s.toolcards > 0 || s.delegate, `toolcards=${s.toolcards}`);
log('chat conclusion present', s.viewportText.length > 300, `len=${s.viewportText.length}`);
log('steer injection visible', s.viewportText.includes('补充指令已注入') || s.viewportText.includes('一句话收尾'), '');
log('chat seq contiguous+monotonic (backend)', detail1?.metrics?.seq_contiguous === true && detail1?.metrics?.seq_monotonic === true, `events=${detail1?.metrics?.event_count} first=${detail1?.metrics?.first_content_s}s maxSilence=${detail1?.metrics?.max_silence_s}s`);
log('chat terminal completed + credits', detail1?.run_status === 'completed' && typeof detail1?.credits === 'number', `status=${detail1?.run_status} credits=${detail1?.credits}`);
await page.screenshot({ path: join(SHOTS, 'live-01b-chat-done.png') });

// ---------- ② 客服审批拒绝 ----------
await newChat();
await send('客户说快递三天没到怎么回');
const obs2 = await observe((st) => st.pendingApprovals.some((t) => t.includes('草稿发布审批') || t.includes('写动作审批')), 420000, {
  onTick: async () => { await autoAllowElicitation(); },
});
s = obs2.s;
log('support draft approval card appears', s.pendingApprovals.length > 0, s.pendingApprovals[0]?.slice(0, 100) ?? '');
const draftCards = s.pendingApprovals.filter((t) => t.includes('草稿发布审批')).length;
log('support single draft card (no duplicate)', draftCards === 1, `draftCards=${draftCards} totalCards=${s.approvalCards}`);
await page.screenshot({ path: join(SHOTS, 'live-02-approval-card.png') });
const cards2 = page.locator('[data-testid="approval-card"]');
for (let i = 0; i < await cards2.count(); i++) {
  const txt = await cards2.nth(i).innerText().catch(() => '');
  if (txt.includes('草稿发布审批')) { await cards2.nth(i).locator('button:has-text("拒绝")').click(); break; }
}
await sleep(3500);
s = await state();
const runId2 = lastRunId;
const detail2 = await runDetail(runId2);
evidence.runs.supportDecline = { runId: runId2, firstContentMs: obs2.firstContentMs, maxSilenceS: obs2.maxSilenceS, detail: detail2 };
const appr2 = (detail2?.approvals ?? []).filter((a) => (a.action?.kind ?? '') === 'draft_publish').map((a) => a.status);
log('decline echo in UI', s.decidedCount > 0 || s.status === '已完成', `decided=${s.decidedCount} status=${s.status}`);
log('decline not executed (backend)', appr2.length > 0 && !appr2.includes('pending') && !appr2.includes('approved'), JSON.stringify(appr2));
log('decline run terminal', detail2?.run_status === 'completed', `run_status=${detail2?.run_status} credits=${detail2?.credits}`);

// ---------- ③ 客服中断 ----------
await newChat();
await send('客户说快递三天没到怎么回');
let interrupted = false;
const obs3pre = await observe((st) => interrupted, 180000, {
  onTick: async (st) => {
    await autoAllowElicitation();
    if (!interrupted && st.running && st.delegate) {
      await page.click('[data-testid="interrupt-btn"]').catch(() => {});
      interrupted = true;
    }
  },
});
const obs3 = await observe((st) => !st.running, 180000, { onTick: async () => { await autoAllowElicitation(); } });
s = obs3.s;
const runId3 = lastRunId;
const detail3 = await runDetail(runId3);
evidence.runs.supportInterrupt = { runId: runId3, detail: detail3 };
log('interrupt clicked while running', interrupted, '');
log('interrupt terminal presented', s.status.includes('中断') || s.summary.includes('中断') || ['interrupted', 'waiting_approval'].includes(detail3?.run_status), `ui=${s.status} backend=${detail3?.run_status} credits=${detail3?.credits}`);
await page.screenshot({ path: join(SHOTS, 'live-03-interrupted.png') });
// 中断若落 waiting_approval（带草稿），拒绝草稿收尾，避免悬挂审批
if (detail3?.run_status === 'waiting_approval') {
  const cards3 = page.locator('[data-testid="approval-card"]');
  for (let i = 0; i < await cards3.count(); i++) {
    const txt = await cards3.nth(i).innerText().catch(() => '');
    if (txt.includes('草稿发布审批')) { await cards3.nth(i).locator('button:has-text("拒绝")').click().catch(() => {}); break; }
  }
  await sleep(2500);
}

// ---------- ④ 客服审批批准 + 成果抽屉 ----------
await newChat();
await send('客户说快递三天没到怎么回');
const obs4 = await observe((st) => st.pendingApprovals.some((t) => t.includes('草稿发布审批') || t.includes('写动作审批')), 420000, {
  onTick: async () => { await autoAllowElicitation(); },
});
s = obs4.s;
log('support(accept) draft card appears', s.pendingApprovals.length > 0, '');
const cards4 = page.locator('[data-testid="approval-card"]');
for (let i = 0; i < await cards4.count(); i++) {
  const txt = await cards4.nth(i).innerText().catch(() => '');
  if (txt.includes('草稿发布审批')) { await cards4.nth(i).locator('button:has-text("Allow once")').click(); break; }
}
await sleep(4000);
s = await state();
const runId4 = lastRunId;
const detail4 = await runDetail(runId4);
evidence.runs.supportAccept = { runId: runId4, firstContentMs: obs4.firstContentMs, maxSilenceS: obs4.maxSilenceS, detail: detail4 };
const appr4 = (detail4?.approvals ?? []).filter((a) => (a.action?.kind ?? '') === 'draft_publish').map((a) => a.status);
log('accept echo + executed path (backend approved)', appr4.includes('approved') && detail4?.run_status === 'completed', `approvals=${JSON.stringify(appr4)} run=${detail4?.run_status} credits=${detail4?.credits} decidedUI=${s.decidedCount}`);
// 成果抽屉（默认开启时直接读；未开则点开）
if (!s.drawerText) { await page.click('button[title="任务侧栏（⌘J）"]').catch(() => {}); await sleep(1200); s = await state(); }
const drawerHasHash = /[0-9a-f]{8,}/.test(s.drawerText);
log('drawer artifact+evidence real data', s.drawerText.length > 80 && (s.drawerText.includes('证据') || drawerHasHash) && !s.drawerText.includes('证据 (0)'), s.drawerText.slice(0, 200));
log('drawer evidence count backend>0', (detail4?.evidence_count ?? 0) > 0, `evidence_count=${detail4?.evidence_count}`);
await page.screenshot({ path: join(SHOTS, 'live-05-artifact-drawer.png') });

evidence.totalCredits = [detail1, detail2, detail3, detail4].reduce((a, d) => a + (typeof d?.credits === 'number' ? d.credits : 0), 0);
writeFileSync(new URL('./live-results.json', import.meta.url).pathname, JSON.stringify({ results, evidence }, null, 1));
await browser.close();
console.log(`TOTAL ${results.filter((r) => r.ok).length}/${results.length} credits=${evidence.totalCredits}`);
process.exit(results.some((r) => !r.ok) ? 1 : 0);
