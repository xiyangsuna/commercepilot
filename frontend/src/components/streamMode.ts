// 流式能力档位归一化（Harness 重构段3 · 模型选择界面）。
// 后端统一模型路由层下发三档：stream_full（真流式）/ stream_text（文本流）/
// staged（分阶段摘要）；字段名与取值在后端并行实现中可能有别名，本层防御式
// 归一：识别不出时返回 ''，界面标注「能力档位待后端下发」，不编造档位。

export type StreamMode = 'stream_full' | 'stream_text' | 'staged';

const FULL_ALIASES = new Set([
  'stream_full', 'full', 'full_stream', 'true_stream', 'streaming_full',
  'native', 'native_stream', 'tool_stream', 'tools_stream', 'token_tool',
  'full_streaming', 'realtime',
]);
const TEXT_ALIASES = new Set([
  'stream_text', 'text', 'text_stream', 'token', 'tokens', 'token_stream',
  'partial', 'partial_stream', 'streaming_text', 'text_only',
]);
const STAGED_ALIASES = new Set([
  'staged', 'stage', 'summary', 'staged_summary', 'stage_summary',
  'none', 'no_stream', 'non_stream', 'nonstream', 'non_streaming',
  'batch', 'off', 'disabled', 'unsupported',
]);

/** 任意后端取值 → 三档归一；未知/缺失返回 ''（待下发，不冒充）。 */
export function normalizeStreamMode(raw: unknown): StreamMode | '' {
  if (typeof raw === 'boolean') return ''; // 布尔 streaming 不是档位，不推断
  const s = String(raw ?? '').trim().toLowerCase().replace(/[-\s]+/g, '_');
  if (!s) return '';
  if (FULL_ALIASES.has(s)) return 'stream_full';
  if (TEXT_ALIASES.has(s)) return 'stream_text';
  if (STAGED_ALIASES.has(s)) return 'staged';
  if (s.includes('full')) return 'stream_full';
  if (s.includes('staged') || s.includes('stage') || s.includes('summary')) return 'staged';
  if (s.includes('text') || s.includes('token')) return 'stream_text';
  return '';
}

const STREAM_KEYS = [
  'stream_mode', 'streaming_mode', 'stream_tier', 'streaming_tier',
  'stream_capability', 'streaming_capability', 'stream_level',
] as const;

function modeFromRecord(rec: Record<string, unknown>): StreamMode | '' {
  for (const key of STREAM_KEYS) {
    const mode = normalizeStreamMode(rec[key]);
    if (mode) return mode;
  }
  // capabilities/capability 嵌套对象（{streaming: 'full'} 等形态）
  for (const nestKey of ['capabilities', 'capability', 'streaming'] as const) {
    const nested = rec[nestKey];
    if (nested && typeof nested === 'object' && !Array.isArray(nested)) {
      const n = nested as Record<string, unknown>;
      const direct = normalizeStreamMode(n.stream_mode ?? n.mode ?? n.tier ?? n.level);
      if (direct) return direct;
      const fromStreaming = normalizeStreamMode(n.streaming);
      if (fromStreaming) return fromStreaming;
    }
  }
  return '';
}

/**
 * 从任意载荷（事件 payload / 快照 config / provider 预设 / 模型条目）提取档位：
 * 先查顶层档位键与嵌套 capabilities，再查 config_snapshot/config/model_info/llm
 * 等常见嵌套容器。全部缺失返回 ''。
 */
export function streamModeOf(source: unknown): StreamMode | '' {
  if (!source || typeof source !== 'object' || Array.isArray(source)) {
    return normalizeStreamMode(source);
  }
  const rec = source as Record<string, unknown>;
  const direct = modeFromRecord(rec);
  if (direct) return direct;
  for (const nestKey of ['config_snapshot', 'config', 'model_info', 'llm', 'model_route', 'route'] as const) {
    const nested = rec[nestKey];
    if (nested && typeof nested === 'object' && !Array.isArray(nested)) {
      const mode = modeFromRecord(nested as Record<string, unknown>);
      if (mode) return mode;
    }
  }
  return '';
}

export function streamModeLabel(mode: StreamMode | string | null | undefined): string {
  const m = normalizeStreamMode(mode ?? '');
  if (m === 'stream_full') return '真流式';
  if (m === 'stream_text') return '文本流';
  if (m === 'staged') return '分阶段摘要';
  return '';
}

export function streamModeHint(mode: StreamMode | string | null | undefined): string {
  const m = normalizeStreamMode(mode ?? '');
  if (m === 'stream_full') return '思考与工具调用逐字流式呈现';
  if (m === 'stream_text') return '文本逐字流式，工具结果整段返回';
  if (m === 'staged') return '当前模型不支持流式，分阶段呈现思考摘要';
  return '能力档位待后端下发';
}

export type StreamBadgeVariant = 'success' | 'info' | 'warning' | 'muted';

export function streamModeBadgeVariant(mode: StreamMode | string | null | undefined): StreamBadgeVariant {
  const m = normalizeStreamMode(mode ?? '');
  if (m === 'stream_full') return 'success';
  if (m === 'stream_text') return 'info';
  if (m === 'staged') return 'warning';
  return 'muted';
}

export function isStagedStream(mode: StreamMode | string | null | undefined): boolean {
  return normalizeStreamMode(mode ?? '') === 'staged';
}
