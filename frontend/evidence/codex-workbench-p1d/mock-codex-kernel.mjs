// P1d 联调 mock：实现 P1a codex_kernel_router 预期接口形状（发问/steer/interrupt/审批/SSE+seq），
// 事件源 = P0 真跑录制 fixture（selection）。仅供前端验收实测，非生产代码。
import http from 'node:http';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

const here = dirname(fileURLToPath(import.meta.url));
const fixture = JSON.parse(readFileSync(join(here, '../../src/codex-workbench/replay-fixtures/selection.json'), 'utf8'));
const SPEED = 30;

const runs = new Map(); // runId -> {events:[], clients:Set, timer, idx, interrupted, decided:Set, steers:[]}
let runCounter = 0;

function sendJson(res, code, obj) {
  const body = JSON.stringify(obj);
  res.writeHead(code, { 'Content-Type': 'application/json', 'Access-Control-Allow-Origin': '*', 'Access-Control-Allow-Credentials': 'true' });
  res.end(body);
}

function emit(run, ev) {
  run.events.push(ev);
  const frame = `data: ${JSON.stringify(ev)}\n\n`;
  for (const res of run.clients) res.write(frame);
}

function scheduleRun(run) {
  const step = () => {
    if (run.interrupted || run.idx >= fixture.events.length) return;
    const src = fixture.events[run.idx];
    run.idx += 1;
    const ev = { ...src, run_id: run.id, seq: run.seq + 1 };
    run.seq = ev.seq;
    // 草稿审批在 mock 中保持待决（等前端 decide），其余照录制发射
    emit(run, ev);
    if (run.idx >= fixture.events.length) return;
    const next = fixture.events[run.idx];
    const delta = Math.max(0, (next.offset_ms ?? 0) - (src.offset_ms ?? 0));
    run.timer = setTimeout(step, Math.min(900, Math.max(4, delta / SPEED)));
  };
  run.timer = setTimeout(step, 60);
}

const server = http.createServer((req, res) => {
  const url = new URL(req.url, 'http://localhost');
  const path = url.pathname;
  if (req.method === 'OPTIONS') {
    res.writeHead(204, { 'Access-Control-Allow-Origin': '*', 'Access-Control-Allow-Credentials': 'true', 'Access-Control-Allow-Headers': 'Content-Type', 'Access-Control-Allow-Methods': 'GET,POST,OPTIONS' });
    return res.end();
  }
  if (path === '/api/health') return sendJson(res, 200, { status: 'ok', ok: true, version: 'mock-p1d', database: 'ok' });
  if (path === '/api/auth/login' && req.method === 'POST') {
    res.writeHead(200, { 'Content-Type': 'application/json', 'Set-Cookie': 'cp_session=mock; Path=/; HttpOnly' });
    return res.end(JSON.stringify({ username: 'sang', role: 'owner', frontends: ['operator', 'admin'] }));
  }
  if (path === '/api/auth/me') return sendJson(res, 200, { username: 'sang', role: 'owner', user: { username: 'sang', displayName: 'sang', role: 'owner' } });
  if (path === '/api/live/events') {
    res.writeHead(200, { 'Content-Type': 'text/event-stream', 'Cache-Control': 'no-cache', Connection: 'keep-alive' });
    res.write(': mock live\n\n');
    const t = setInterval(() => res.write(': ping\n\n'), 15000);
    req.on('close', () => clearInterval(t));
    return;
  }
  if (path === '/api/codex-kernel/health') return sendJson(res, 200, { ok: true, engine: 'codex', version: '0.179.0-mock' });
  if (path === '/api/codex-kernel/threads') return sendJson(res, 200, { items: [] });
  if (path === '/api/codex-kernel/tasks' && req.method === 'POST') {
    let body = '';
    req.on('data', (c) => (body += c));
    req.on('end', () => {
      runCounter += 1;
      const id = `mock-run-${runCounter}`;
      const run = { id, events: [], clients: new Set(), idx: 0, seq: 0, interrupted: false, decided: new Set(), steers: [], timer: null };
      runs.set(id, run);
      scheduleRun(run);
      sendJson(res, 200, { run_id: id, thread_id: fixture.thread_id });
    });
    return;
  }
  const evMatch = path.match(/^\/api\/codex-kernel\/runs\/([^/]+)\/events$/);
  if (evMatch) {
    const run = runs.get(decodeURIComponent(evMatch[1]));
    if (!run) return sendJson(res, 404, { detail: 'run not found' });
    const after = Number(url.searchParams.get('after_seq') || 0);
    res.writeHead(200, { 'Content-Type': 'text/event-stream', 'Cache-Control': 'no-cache', Connection: 'keep-alive', 'Access-Control-Allow-Origin': '*' });
    for (const ev of run.events) if (ev.seq > after) res.write(`data: ${JSON.stringify(ev)}\n\n`);
    run.clients.add(res);
    req.on('close', () => run.clients.delete(res));
    return;
  }
  const steerMatch = path.match(/^\/api\/codex-kernel\/runs\/([^/]+)\/steer$/);
  if (steerMatch && req.method === 'POST') {
    const run = runs.get(decodeURIComponent(steerMatch[1]));
    let body = '';
    req.on('data', (c) => (body += c));
    req.on('end', () => {
      const text = JSON.parse(body || '{}').text || '';
      run.steers.push(text);
      run.seq += 1;
      emit(run, { run_id: run.id, seq: run.seq, type: 'delegate_commentary', payload: { text: `收到补充指令「${text}」，已在当前轮次边界注入，后续取证按新约束执行。`, qoder_turn: 99, source_label: '执行引擎' } });
      sendJson(res, 200, { ok: true, injected: true });
    });
    return;
  }
  const intMatch = path.match(/^\/api\/codex-kernel\/runs\/([^/]+)\/interrupt$/);
  if (intMatch && req.method === 'POST') {
    const run = runs.get(decodeURIComponent(intMatch[1]));
    run.interrupted = true;
    if (run.timer) clearTimeout(run.timer);
    run.seq += 1;
    emit(run, { run_id: run.id, seq: run.seq, type: 'turn_completed', payload: { turn: { status: 'interrupted' } } });
    return sendJson(res, 200, { ok: true });
  }
  const decMatch = path.match(/^\/api\/codex-kernel\/runs\/([^/]+)\/approvals\/([^/]+)\/decide$/);
  if (decMatch && req.method === 'POST') {
    const run = runs.get(decodeURIComponent(decMatch[1]));
    const approvalId = decodeURIComponent(decMatch[2]);
    let body = '';
    req.on('data', (c) => (body += c));
    req.on('end', () => {
      const decision = JSON.parse(body || '{}').decision || 'decline';
      if (run.decided.has(approvalId)) return sendJson(res, 200, { ok: true, idempotent: true });
      run.decided.add(approvalId);
      run.seq += 1;
      emit(run, { run_id: run.id, seq: run.seq, type: 'approval_decided', payload: { approval_id: approvalId, decision, note: 'mock 后端已记录决定（防重放）' } });
      sendJson(res, 200, { ok: true });
    });
    return;
  }
  const artMatch = path.match(/^\/api\/agent\/runs\/([^/]+)\/artifacts$/);
  if (artMatch) {
    return sendJson(res, 200, { items: fixture.drafts.map((d) => ({ artifact_id: d.id, kind: d.kind, title: d.title, version: 1, content_hash: 'mock', approval_status: 'pending', execution_status: 'not_executed', summary: d.conclusionDetail })) });
  }
  const evdMatch = path.match(/^\/api\/agent\/runs\/([^/]+)\/evidence$/);
  if (evdMatch) {
    return sendJson(res, 200, { items: fixture.evidence.map((e) => ({ evidence_id: e.id, run_id: 'mock', source: e.source, domain: 'selection', resource_ref: e.id, fetched_at: e.data_time, content_hash: e.content_hash, is_demo: false, quality_scope: 'real', summary: '' })), total: fixture.evidence.length });
  }
  if (path.startsWith('/api/')) return sendJson(res, 404, { detail: 'mock: not implemented' });
  res.writeHead(404); res.end();
});

server.listen(19080, '127.0.0.1', () => console.log('mock codex-kernel on :19080'));
