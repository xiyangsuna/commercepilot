import fs from 'node:fs/promises';
import path from 'node:path';

const ROOT = process.env.HOME + '/workspace/commercepilot';
const BASE = 'http://127.0.0.1:8899';
const CDP_HTTP = 'http://127.0.0.1:9222';
const SHOT_DIR = path.join(ROOT, 'docs/screenshots');
const EVIDENCE_DIR = path.join(ROOT, 'backend/evidence/deep2-pages');
await fs.mkdir(SHOT_DIR, { recursive: true });
await fs.mkdir(EVIDENCE_DIR, { recursive: true });

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
async function getTarget() {
  const list = await (await fetch(`${CDP_HTTP}/json/list`)).json();
  let page = list.find((x) => x.type === 'page');
  if (!page) {
    page = await (await fetch(`${CDP_HTTP}/json/new?about:blank`, { method: 'PUT' })).json();
  }
  return page;
}
const target = await getTarget();
const ws = new WebSocket(target.webSocketDebuggerUrl);
await new Promise((resolve, reject) => { ws.onopen = resolve; ws.onerror = reject; });
let nextId = 1;
const pending = new Map();
const requests = [];
const consoleMessages = [];
const failures = [];
ws.onmessage = (ev) => {
  const msg = JSON.parse(ev.data);
  if (msg.id && pending.has(msg.id)) {
    const { resolve, reject } = pending.get(msg.id);
    pending.delete(msg.id);
    if (msg.error) reject(new Error(JSON.stringify(msg.error))); else resolve(msg.result);
    return;
  }
  if (msg.method === 'Network.requestWillBeSent') {
    requests.push({ at: new Date().toISOString(), url: msg.params.request.url, method: msg.params.request.method, type: msg.params.type });
  }
  if (msg.method === 'Network.loadingFailed') failures.push({ at: new Date().toISOString(), errorText: msg.params.errorText, type: msg.params.type });
  if (msg.method === 'Runtime.consoleAPICalled') consoleMessages.push({ type: msg.params.type, args: msg.params.args?.map((a) => a.value ?? a.description ?? '').join(' ') });
  if (msg.method === 'Runtime.exceptionThrown') consoleMessages.push({ type: 'exception', args: msg.params.exceptionDetails?.text ?? 'exception' });
};
function send(method, params = {}) {
  const id = nextId++;
  ws.send(JSON.stringify({ id, method, params }));
  return new Promise((resolve, reject) => pending.set(id, { resolve, reject }));
}
async function evalJs(expression, awaitPromise = true) {
  const res = await send('Runtime.evaluate', { expression, awaitPromise, returnByValue: true, timeout: 15000 });
  if (res.exceptionDetails) throw new Error(res.exceptionDetails.text || 'evaluate failed');
  return res.result?.value;
}
async function navigate(url) {
  await send('Page.navigate', { url });
  await sleep(1200);
}
async function bodyText() {
  return await evalJs(`document.body ? document.body.innerText : ''`);
}
async function waitFor(predicateExpr, label, timeout = 20000) {
  const start = Date.now();
  let last = '';
  while (Date.now() - start < timeout) {
    const ok = await evalJs(predicateExpr).catch(() => false);
    if (ok) return true;
    last = await bodyText().catch(() => '');
    await sleep(300);
  }
  throw new Error(`timeout waiting ${label}; body=${last.slice(0, 1200)}`);
}
async function waitText(text, timeout = 20000) {
  return waitFor(`document.body && document.body.innerText.includes(${JSON.stringify(text)})`, text, timeout);
}
async function clickText(text, opts = {}) {
  const exact = opts.exact !== false;
  const clicked = await evalJs(`(() => {
    const wanted = ${JSON.stringify(text)};
    const els = [...document.querySelectorAll('button,a,[role="button"],[role="tab"]')].filter((el) => {
      const t = (el.innerText || el.textContent || '').trim();
      return ${exact ? '(t === wanted || t.split("\\n")[0].trim() === wanted)' : 't.includes(wanted)'} && !el.disabled && el.offsetParent !== null;
    });
    const el = els[0];
    if (!el) return false;
    el.scrollIntoView({block:'center'});
    el.click();
    return true;
  })()`);
  if (!clicked) throw new Error(`button not found: ${text}; body=${(await bodyText()).slice(0, 1000)}`);
  await sleep(opts.wait ?? 900);
  return true;
}
async function clickAny(texts, opts = {}) {
  let lastErr;
  for (const t of texts) {
    try { await clickText(t, { exact: false, wait: opts.wait ?? 1200 }); return t; } catch (e) { lastErr = e; }
  }
  if (opts.optional) return null;
  throw lastErr;
}
async function setInput(placeholder, value) {
  const ok = await evalJs(`(() => {
    const el = [...document.querySelectorAll('input')].find((x) => x.placeholder === ${JSON.stringify(placeholder)});
    if (!el) return false;
    const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;
    setter.call(el, ${JSON.stringify(value)});
    el.dispatchEvent(new Event('input', { bubbles: true }));
    el.dispatchEvent(new Event('change', { bubbles: true }));
    return true;
  })()`);
  if (!ok) throw new Error(`input not found ${placeholder}`);
}
async function login(username, password) {
  await waitText('登录', 15000);
  await setInput('请输入用户名', username);
  await setInput('请输入密码', password);
  await clickText('登录');
  await sleep(1500);
}
async function screenshot(name) {
  await sleep(500);
  const res = await send('Page.captureScreenshot', { format: 'png', captureBeyondViewport: false });
  const file = path.join(SHOT_DIR, name);
  await fs.writeFile(file, Buffer.from(res.data, 'base64'));
  return file;
}
let consoleMark = 0;
async function reloadPage() {
  await send('Page.reload', { ignoreCache: true });
  await sleep(1800);
  await waitText('演示数据（Mock）', 20000);
}
function isDynamicImportFailure(check) {
  return (check.renderErrors ?? []).some((e) => e.includes('dynamically imported module'));
}
async function pageCheck(label, expectedTexts = []) {
  await sleep(1500);
  const text = await bodyText();
  const metrics = await evalJs(`({ scrollWidth: document.documentElement.scrollWidth, clientWidth: document.documentElement.clientWidth, bodyScrollWidth: document.body.scrollWidth })`);
  const newConsole = consoleMessages.slice(consoleMark);
  consoleMark = consoleMessages.length;
  const renderErrors = newConsole.filter((m) => /render error|TypeError|ReferenceError|Cannot read properties/.test(m.args ?? '')).map((m) => String(m.args).slice(0, 300));
  const checks = {
    label,
    textLength: text.length,
    hasMock: text.includes('演示数据（Mock）'),
    hasUnconnected: text.includes('服务未连接') || text.includes('连接已断开'),
    hasLoading: text.includes('正在连接服务') || text.includes('正在加载'),
    hasErrorBoundary: text.includes('这个页面暂时打不开') || text.includes('页面加载时遇到了问题'),
    renderErrors,
    expected: expectedTexts.map((t) => ({ text: t, found: text.includes(t) })),
    metrics,
    snippet: text.slice(0, 600),
  };
  checks.pass = checks.textLength > 250 && checks.hasMock && !checks.hasUnconnected && !checks.hasErrorBoundary && renderErrors.length === 0 && checks.expected.every((x) => x.found);
  if (!checks.pass) checks.error = checks.hasErrorBoundary ? '触发错误边界' : renderErrors.length ? `渲染错误: ${renderErrors[0]}` : '内容断言未通过';
  return checks;
}
async function clearAndNavigate(url) {
  await navigate(url);
  await evalJs(`try { localStorage.clear(); sessionStorage.clear(); } catch {} true`);
  await navigate(url);
}

await send('Page.enable');
await send('Network.enable');
await send('Network.setCacheDisabled', { cacheDisabled: true });
await send('Runtime.enable');
await send('Emulation.setDeviceMetricsOverride', { width: 1440, height: 1000, deviceScaleFactor: 1, mobile: false });

const results = { startedAt: new Date().toISOString(), base: BASE, opsPages: [], adminPages: [], flow: [], screenshots: [], assertions: {} };

// Ops login + pages
await clearAndNavigate(`${BASE}/`);
const requestMarkBeforeLogin = requests.length;
await login('operator', 'operator123');
await waitText('演示数据（Mock）', 20000);
await waitText('今日待办', 20000);
const requestMarkAfterLogin = requests.length;
results.assertions.opsLoginRequests = requests.slice(requestMarkBeforeLogin, requestMarkAfterLogin);
results.screenshots.push(await screenshot('v13-pages-ops.png'));
results.opsPages.push(await pageCheck('今日待办', ['今日待办']));
const opsNav = ['通知中心', '选品决策', '上架物料', '在售商品', '数据导入', '订单管理', '售后工单', '库存台账', '发货记录', '客户档案', '评价管理', '客服处理', '活动策划', '热点日报', '经营告警', '经营复盘', '导出中心', '操作日志', 'Agent 团队'];
for (const label of opsNav) {
  try {
    await clickText(label);
    let check = await pageCheck(label, [label === 'Agent 团队' ? 'Agent' : label]);
    if (!check.pass && isDynamicImportFailure(check)) {
      // 懒加载 chunk 偶发被中止（静态单线程服务竞态）：刷新后重进该页再断言
      await reloadPage();
      await clickText(label);
      check = await pageCheck(label, [label === 'Agent 团队' ? 'Agent' : label]);
      check.retriedAfterDynamicImportFailure = true;
    }
    results.opsPages.push(check);
  } catch (e) {
    results.opsPages.push({ label, pass: false, error: String(e.message ?? e), snippet: (await bodyText()).slice(0, 600) });
  }
}

// Demo flow
await clickText('选品决策');
await waitText('宠物智能喂食器', 20000);
results.flow.push(await pageCheck('flow-selection', ['宠物智能喂食器']));
results.screenshots.push(await screenshot('v13-pages-selection.png'));
await clickAny(['深度分析', '分析'], { wait: 1600 });
await sleep(1500);
await clickAny(['启动自主循环', '自主循环', '开始分析', '启动分析', '快速初筛', '深度分析'], { optional: true, wait: 2500 });
await sleep(4500);
let flowAnalysisCheck = await pageCheck('flow-analysis', ['分析']);
if (!flowAnalysisCheck.pass && isDynamicImportFailure(flowAnalysisCheck)) {
  await reloadPage();
  await clickText('选品决策');
  await waitText('宠物智能喂食器', 20000);
  await clickAny(['深度分析', '分析'], { wait: 1600 });
  await sleep(1500);
  await clickAny(['启动自主循环', '自主循环', '开始分析', '启动分析', '快速初筛', '深度分析'], { optional: true, wait: 2500 });
  await sleep(4500);
  flowAnalysisCheck = await pageCheck('flow-analysis', ['分析']);
  flowAnalysisCheck.retriedAfterDynamicImportFailure = true;
}
results.flow.push(flowAnalysisCheck);
results.screenshots.push(await screenshot('v13-pages-analysis.png'));
await clickText('上架物料');
await sleep(1200);
await clickAny(['启动流水线', '开始流水线', '生成物料', '生成上架物料', '启动'], { optional: true, wait: 2500 });
await clickAny(['批准', '推进', '继续'], { optional: true, wait: 1800 });
await clickAny(['生成物料', '生成上架物料', '生成'], { optional: true, wait: 2500 });
results.flow.push(await pageCheck('flow-listing', ['上架物料']));
results.screenshots.push(await screenshot('v13-pages-listing.png'));
await clickText('客服处理');
await sleep(1200);
await clickAny(['批准', '通过'], { optional: true, wait: 1500 });
await clickAny(['确认发送', '发送'], { optional: true, wait: 1500 });
results.flow.push(await pageCheck('flow-support', ['客服处理']));
results.screenshots.push(await screenshot('v13-pages-support.png'));
await clickText('经营复盘');
await sleep(1200);
results.flow.push(await pageCheck('flow-review', ['经营复盘']));
results.screenshots.push(await screenshot('v13-pages-review.png'));
const requestMarkAfterOpsFlow = requests.length;
results.assertions.afterOpsLoginRequests = requests.slice(requestMarkAfterLogin, requestMarkAfterOpsFlow);
results.assertions.afterOpsLoginApiRequests = results.assertions.afterOpsLoginRequests.filter((r) => new URL(r.url).pathname.startsWith('/api/'));
results.assertions.afterOpsLogin8000Requests = results.assertions.afterOpsLoginRequests.filter((r) => r.url.includes(':8000') || r.url.includes('localhost:8000'));

// Admin login + pages
await clearAndNavigate(`${BASE}/admin.html`);
const adminRequestMarkBeforeLogin = requests.length;
await login('admin', 'admin123');
await waitText('管理概览', 20000);
await waitText('演示数据（Mock）', 20000);
const adminRequestMarkAfterLogin = requests.length;
results.assertions.adminLoginRequests = requests.slice(adminRequestMarkBeforeLogin, adminRequestMarkAfterLogin);
results.screenshots.push(await screenshot('v13-pages-admin.png'));
results.adminPages.push(await pageCheck('管理概览', ['管理概览']));
const adminNav = ['用户管理', '用户详情', '个性化配置', '组织管理', '安全管控', '用户终端', '模型管理', '数字员工', 'AI 资产管理', '版本中心', 'Agent 平台', '知识库管理', '评估与发布门禁', 'LLM 配置状态', '订阅与用量', '数据统计', '日志审计', '网页发布', '商家成本配置', '客服政策库', '店铺设置', '自动化任务', '运行记录', '系统健康与备份', '备份与恢复', '开放平台', '集成管理', '通知连接器', '项目连接器', '数据源与连接器', '店铺与渠道'];
for (const label of adminNav) {
  try {
    await clickText(label);
    let check = await pageCheck(label, [label]);
    if (!check.pass && isDynamicImportFailure(check)) {
      await reloadPage();
      await clickText(label);
      check = await pageCheck(label, [label]);
      check.retriedAfterDynamicImportFailure = true;
    }
    results.adminPages.push(check);
  } catch (e) {
    results.adminPages.push({ label, pass: false, error: String(e.message ?? e), snippet: (await bodyText()).slice(0, 600) });
  }
}
const adminRequestMarkAfterPages = requests.length;
results.assertions.afterAdminLoginRequests = requests.slice(adminRequestMarkAfterLogin, adminRequestMarkAfterPages);
results.assertions.afterAdminLoginApiRequests = results.assertions.afterAdminLoginRequests.filter((r) => new URL(r.url).pathname.startsWith('/api/'));
results.assertions.afterAdminLogin8000Requests = results.assertions.afterAdminLoginRequests.filter((r) => r.url.includes(':8000') || r.url.includes('localhost:8000'));

// Operator denied in admin
await clearAndNavigate(`${BASE}/admin.html`);
await login('operator', 'operator123');
await sleep(1500);
const deniedText = await bodyText();
results.assertions.operatorAdminDenied = { pass: deniedText.includes('返回运营端') && (deniedText.includes('无权') || deniedText.includes('仅管理员') || deniedText.includes('管理后台')), snippet: deniedText.slice(0, 800) };

// Mobile ops
await send('Emulation.setDeviceMetricsOverride', { width: 375, height: 812, deviceScaleFactor: 2, mobile: true });
await clearAndNavigate(`${BASE}/`);
await login('operator', 'operator123');
await waitText('演示数据（Mock）', 20000);
results.mobile = [];
for (const label of ['今日待办', '选品决策', '订单管理', '客服处理', '经营复盘']) {
  try {
    if (label !== '今日待办') {
      // mobile nav is in sheet; open menu first if nav button not visible
      const hasNav = await evalJs(`[...document.querySelectorAll('button')].some((b) => (b.innerText||'').trim() === ${JSON.stringify(label)} && b.offsetParent !== null)`);
      if (!hasNav) await evalJs(`document.querySelector('button[aria-label="打开导航"]')?.click(); true`);
      await sleep(500);
      await clickText(label);
    }
    const check = await pageCheck(`mobile-${label}`, [label]);
    check.noHorizontalOverflow = check.metrics.scrollWidth <= check.metrics.clientWidth + 2 && check.metrics.bodyScrollWidth <= check.metrics.clientWidth + 2;
    check.pass = check.pass && check.noHorizontalOverflow;
    results.mobile.push(check);
  } catch (e) {
    results.mobile.push({ label, pass: false, error: String(e.message ?? e), snippet: (await bodyText()).slice(0, 600) });
  }
}
results.screenshots.push(await screenshot('v13-pages-mobile-ops.png'));

// Real mode regression: backend session + no backend static server
await send('Emulation.setDeviceMetricsOverride', { width: 1440, height: 1000, deviceScaleFactor: 1, mobile: false });
await clearAndNavigate(`${BASE}/`);
await evalJs(`localStorage.setItem('cp_session', JSON.stringify({ token:'real-test', user:{ id:'real-operator', username:'operator', displayName:'运营专员', role:'operator' }, frontends:['ops'], source:'backend', loggedInAt:new Date().toISOString() })); true`);
await navigate(`${BASE}/`);
await waitText('服务未连接', 20000);
const realText = await bodyText();
results.assertions.realModeNoBackend = {
  pass: realText.includes('服务未连接') && !realText.includes('演示数据（Mock）：当前为 GitHub Pages 展示模式'),
  hasMockBanner: realText.includes('演示数据（Mock）：当前为 GitHub Pages 展示模式'),
  snippet: realText.slice(0, 1000),
};

results.requests = requests;
results.failures = failures;
results.consoleMessages = consoleMessages.slice(-100);
results.finishedAt = new Date().toISOString();
results.summary = {
  opsPagesPass: results.opsPages.filter((x) => x.pass).length,
  opsPagesTotal: results.opsPages.length,
  adminPagesPass: results.adminPages.filter((x) => x.pass).length,
  adminPagesTotal: results.adminPages.length,
  flowPass: results.flow.filter((x) => x.pass).length,
  flowTotal: results.flow.length,
  mobilePass: results.mobile.filter((x) => x.pass).length,
  mobileTotal: results.mobile.length,
  afterOpsLoginApiCount: results.assertions.afterOpsLoginApiRequests.length,
  afterOpsLogin8000Count: results.assertions.afterOpsLogin8000Requests.length,
  afterAdminLoginApiCount: results.assertions.afterAdminLoginApiRequests.length,
  afterAdminLogin8000Count: results.assertions.afterAdminLogin8000Requests.length,
  renderErrorCount: [...results.opsPages, ...results.adminPages, ...results.flow, ...results.mobile].reduce((n, x) => n + (x.renderErrors?.length ?? 0), 0),
  errorBoundaryCount: [...results.opsPages, ...results.adminPages, ...results.flow, ...results.mobile].filter((x) => x.hasErrorBoundary).length,
};
await fs.writeFile(path.join(EVIDENCE_DIR, 'static-test-results.json'), JSON.stringify(results, null, 2));
const md = `# deep2-pages 静态实测记录\n\n- 静态服务：${BASE}（python http.server，无后端进程）\n- 运营端页面：${results.summary.opsPagesPass}/${results.summary.opsPagesTotal} 通过\n- 管理后台页面：${results.summary.adminPagesPass}/${results.summary.adminPagesTotal} 通过\n- 演示动线：${results.summary.flowPass}/${results.summary.flowTotal} 通过\n- 移动端 375px：${results.summary.mobilePass}/${results.summary.mobileTotal} 通过\n- 运营端登录后 /api 请求：${results.summary.afterOpsLoginApiCount}；:8000 请求：${results.summary.afterOpsLogin8000Count}\n- 管理后台登录后 /api 请求：${results.summary.afterAdminLoginApiCount}；:8000 请求：${results.summary.afterAdminLogin8000Count}\n- operator 进入管理后台被拒：${results.assertions.operatorAdminDenied.pass ? '通过' : '未通过'}\n- 真实模式无后端显示未连接卡且无 Mock 横幅：${results.assertions.realModeNoBackend.pass ? '通过' : '未通过'}\n- 渲染错误（console）计数：${results.summary.renderErrorCount}；错误边界页计数：${results.summary.errorBoundaryCount}\n\n## 截图\n${results.screenshots.map((s) => `- ${s}`).join('\n')}\n\n## 失败/未通过页面\n${[...results.opsPages, ...results.adminPages, ...results.flow, ...results.mobile].filter((x) => !x.pass).map((x) => `- ${x.label}: ${x.error ?? '内容断言未通过'}; snippet=${String(x.snippet ?? '').slice(0, 220)}`).join('\n') || '- 无'}\n`;
await fs.writeFile(path.join(EVIDENCE_DIR, 'static-test-summary.md'), md);
console.log(JSON.stringify(results.summary, null, 2));
ws.close();
