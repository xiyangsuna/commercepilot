import assert from 'node:assert/strict';
import test from 'node:test';
import { presentArtifact, presentedMainText } from '../src/codex-workbench/artifact-presenter.ts';

const NO_RAW_JSON = /^\s*[{[]|"[a-z_]+":/m;

test('support draft renders friendly body, no raw JSON in main area', () => {
  const p = presentArtifact('support_draft', {
    title: '商品划痕退款诉求—客服回复草稿',
    draft_text: '您好，很抱歉收到的商品有划痕。',
    based_on_evidence_ids: ['ev_1', 'ev_2'],
  });
  assert.equal(p.title, '商品划痕退款诉求—客服回复草稿');
  assert.equal(p.kindLabel, '客服回复草稿');
  assert.match(presentedMainText(p), /回复正文/);
  assert.match(presentedMainText(p), /证据 2 条/);
  assert.doesNotMatch(presentedMainText(p), NO_RAW_JSON);
  assert.match(p.techJson, /draft_text/);
});

test('listing material fields become Chinese kv rows', () => {
  const p = presentArtifact('listing_draft', JSON.stringify({
    title: '宠物智能喂食器', price_cny: 299, cost_cny: 180,
    selling_points: ['定时定量', 'APP 远程控制'], platform: '淘宝',
  }));
  const main = presentedMainText(p);
  assert.match(main, /售价（元）：299/);
  assert.match(main, /卖点/);
  assert.match(main, /定时定量/);
  assert.doesNotMatch(main, NO_RAW_JSON);
});

test('write proposal shows Chinese action and content', () => {
  const p = presentArtifact('write_proposal', {
    tool: 'support.create_ticket', args: { text: '创建售后工单：划痕退款' },
  });
  const main = presentedMainText(p);
  assert.match(main, /创建售后工单/);
  assert.match(main, /执行内容/);
  assert.doesNotMatch(main, NO_RAW_JSON);
});

test('report draft markdown body preserved as text', () => {
  const p = presentArtifact('report_draft', {
    title: '近期经营复盘', content: '# 复盘\n\n## 结论\n先处理履约异常。',
  });
  assert.match(presentedMainText(p), /先处理履约异常/);
  assert.doesNotMatch(presentedMainText(p), NO_RAW_JSON);
});
