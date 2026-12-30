// P0 真跑回放 fixture（由 generate_fixtures.py 从 evidence/qoder-*.jsonl 转换生成）。
// 数据为真实录制：选品（waiting_approval）/ 客服（waiting_approval）/ 闲聊（completed）。
import type { ReplayFixture } from '../types';
import selection from './selection.json';
import support from './support.json';
import chat from './chat.json';

export const REPLAY_FIXTURES: ReplayFixture[] = [
  selection as unknown as ReplayFixture,
  support as unknown as ReplayFixture,
  chat as unknown as ReplayFixture,
];

export function fixtureByCase(caseId: string): ReplayFixture | undefined {
  return REPLAY_FIXTURES.find((f) => f.case === caseId);
}
