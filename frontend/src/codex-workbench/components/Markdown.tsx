// 轻量 Markdown 渲染（标题/列表/加粗/代码/证据引用 chip），沿原型实现迁入。
import React from 'react';

function renderInline(s: string, key: number): React.ReactNode {
  const parts = s.split(/(\*\*[^*]+\*\*|`[^`]+`|\[ev_[a-z0-9_]+\])/gi);
  return (
    <React.Fragment key={key}>
      {parts.map((p, i) => {
        if (p.startsWith('**')) return <strong key={i}>{p.slice(2, -2)}</strong>;
        if (p.startsWith('`')) return <code key={i} className="cw-md-code">{p.slice(1, -1)}</code>;
        if (/^\[ev_[a-z0-9_]+\]$/i.test(p)) return <span key={i} className="cw-ev-chip">{p.slice(1, -1)}</span>;
        return <React.Fragment key={i}>{p}</React.Fragment>;
      })}
    </React.Fragment>
  );
}

export default function Markdown({ text }: { text: string }) {
  const blocks: React.ReactNode[] = [];
  const lines = text.split('\n');
  let list: string[] = [];
  const flush = (k: number) => {
    if (list.length) {
      blocks.push(
        <ul key={`ul${k}`} className="cw-md-ul">
          {list.map((li, i) => <li key={i}>{renderInline(li, i)}</li>)}
        </ul>,
      );
      list = [];
    }
  };
  lines.forEach((ln, i) => {
    if (ln.startsWith('- ')) { list.push(ln.slice(2)); return; }
    flush(i);
    if (!ln.trim()) return;
    if (ln.startsWith('# ')) blocks.push(<h1 key={i} className="cw-md-h1">{renderInline(ln.slice(2), i)}</h1>);
    else if (ln.startsWith('## ')) blocks.push(<h2 key={i} className="cw-md-h2">{renderInline(ln.slice(3), i)}</h2>);
    else if (ln.startsWith('### ')) blocks.push(<h3 key={i} className="cw-md-h3">{renderInline(ln.slice(4), i)}</h3>);
    else blocks.push(<p key={i} className="cw-md-p">{renderInline(ln, i)}</p>);
  });
  flush(9999);
  return <div className="cw-md">{blocks}</div>;
}
