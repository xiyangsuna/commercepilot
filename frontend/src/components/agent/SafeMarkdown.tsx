// 安全 Markdown 渲染（方案 §5.4）：禁用原始 HTML（全部按文本转义后
// 由 React 节点渲染），链接仅允许 http/https/mailto 与站内 hash，
// 其余协议降级为纯文本。不使用 dangerouslySetInnerHTML。
import { Fragment, memo, useMemo, type ReactNode } from 'react';

const SAFE_PROTOCOLS = ['http:', 'https:', 'mailto:'];

export function safeHref(raw: string): string | null {
  const href = raw.trim();
  if (href.startsWith('#')) return href;
  try {
    const url = new URL(href, window.location.href);
    if (SAFE_PROTOCOLS.includes(url.protocol)) return url.href;
    return null;
  } catch {
    return null;
  }
}

function renderInline(text: string, keyPrefix: string): ReactNode[] {
  const nodes: ReactNode[] = [];
  // 依次匹配：代码 `x`、粗体 **x**、链接 [t](u)、斜体 *x*
  const pattern = /(`[^`]+`)|(\*\*[^*]+\*\*)|(\[[^\]]+\]\([^)\s]+\))|(\*[^*]+\*)/g;
  let last = 0;
  let match: RegExpExecArray | null;
  let i = 0;
  while ((match = pattern.exec(text)) !== null) {
    if (match.index > last) nodes.push(text.slice(last, match.index));
    const token = match[0];
    const key = `${keyPrefix}-${i++}`;
    if (token.startsWith('`')) {
      nodes.push(<code key={key} className="rounded bg-muted px-1 py-0.5 text-[0.85em]">{token.slice(1, -1)}</code>);
    } else if (token.startsWith('**')) {
      nodes.push(<strong key={key}>{token.slice(2, -2)}</strong>);
    } else if (token.startsWith('[')) {
      const close = token.indexOf('](');
      const label = token.slice(1, close);
      const href = safeHref(token.slice(close + 2, -1));
      nodes.push(href
        ? <a key={key} href={href} target={href.startsWith('#') ? undefined : '_blank'} rel="noreferrer noopener" className="text-primary underline-offset-2 hover:underline">{label}</a>
        : <span key={key}>{label}</span>);
    } else {
      nodes.push(<em key={key}>{token.slice(1, -1)}</em>);
    }
    last = match.index + token.length;
  }
  if (last < text.length) nodes.push(text.slice(last));
  return nodes;
}

function parseMarkdownBlocks(text: string): ReactNode[] {
  const lines = (text ?? '').split(/\r?\n/);
  const blocks: ReactNode[] = [];
  let listItems: string[] = [];
  let codeLines: string[] | null = null;
  let key = 0;

  const flushList = () => {
    if (!listItems.length) return;
    const items = listItems;
    listItems = [];
    blocks.push(
      <ul key={`ul-${key++}`} className="list-disc space-y-1 pl-5">
        {items.map((item, idx) => <li key={idx}>{renderInline(item, `li-${key}-${idx}`)}</li>)}
      </ul>,
    );
  };

  for (const line of lines) {
    if (line.trim().startsWith('```')) {
      if (codeLines) {
        blocks.push(<pre key={`pre-${key++}`} className="overflow-x-auto rounded-md bg-muted p-3 text-xs leading-5">{codeLines.join('\n')}</pre>);
        codeLines = null;
      } else {
        flushList();
        codeLines = [];
      }
      continue;
    }
    if (codeLines) { codeLines.push(line); continue; }
    const heading = line.match(/^(#{1,4})\s+(.*)$/);
    if (heading) {
      flushList();
      const level = heading[1].length;
      const cls = level <= 2 ? 'text-base font-semibold' : 'text-sm font-semibold';
      blocks.push(<p key={`h-${key++}`} className={cls}>{renderInline(heading[2], `h-${key}`)}</p>);
      continue;
    }
    const listMatch = line.match(/^\s*(?:[-*+]|\d+[.)])\s+(.*)$/);
    if (listMatch) { listItems.push(listMatch[1]); continue; }
    if (/^\s*(?:-{3,}|\*{3,})\s*$/.test(line)) { flushList(); blocks.push(<hr key={`hr-${key++}`} className="border-border" />); continue; }
    if (!line.trim()) { flushList(); continue; }
    flushList();
    blocks.push(<p key={`p-${key++}`}>{renderInline(line, `p-${key}`)}</p>);
  }
  flushList();
  if (codeLines) blocks.push(<pre key={`pre-${key++}`} className="overflow-x-auto rounded-md bg-muted p-3 text-xs leading-5">{codeLines.join('\n')}</pre>);
  return blocks;
}

/** memo 化：text 不变不重解析（结论/思考块在事件帧中反复渲染时跳过全量解析）。 */
const SafeMarkdown = memo(function SafeMarkdown({ text, className }: { text: string; className?: string }) {
  const blocks = useMemo(() => parseMarkdownBlocks(text ?? ''), [text]);
  return (
    <div className={className ?? 'space-y-2 text-sm leading-6'}>
      {blocks.map((b, i) => <Fragment key={i}>{b}</Fragment>)}
    </div>
  );
});

export default SafeMarkdown;
