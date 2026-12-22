// SteerQueue：steer 队列卡（真实宿主状态）——运行中输入进队列，
// Send now 在 turn 边界注入；可编辑/取消。真实化后无「示意」标注。
import { useState } from 'react';

export interface QueuedMessage {
  id: string;
  text: string;
  state: 'queued' | 'injecting';
}

export default function SteerQueue({
  queue,
  onSendNow,
  onEdit,
  onCancel,
}: {
  queue: QueuedMessage[];
  onSendNow: (id: string) => void;
  onEdit: (id: string, text: string) => void;
  onCancel: (id: string) => void;
}) {
  const [editing, setEditing] = useState<string | null>(null);
  const [draft, setDraft] = useState('');
  if (!queue.length) return null;
  return (
    <div className="cw-queue" data-testid="queue-card">
      {queue.map((q) => (
        <div key={q.id} className="cw-queue-card">
          <span className="cw-queue-tag">{q.state === 'injecting' ? '注入中' : '队列'}</span>
          {editing === q.id ? (
            <input
              className="cw-queue-input"
              value={draft}
              autoFocus
              onChange={(e) => setDraft(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') { onEdit(q.id, draft); setEditing(null); }
                if (e.key === 'Escape') setEditing(null);
              }}
            />
          ) : (
            <span className="cw-queue-text">{q.text}</span>
          )}
          <button className="cw-mini-btn" onClick={() => onSendNow(q.id)}>Send now</button>
          <button className="cw-mini-btn" onClick={() => { setEditing(q.id); setDraft(q.text); }}>编辑</button>
          <button className="cw-mini-btn" onClick={() => onCancel(q.id)}>取消</button>
        </div>
      ))}
    </div>
  );
}
