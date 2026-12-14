// 截图 harness（deep2-taskcenter 验收用）：协调者合并导航后可删除本文件与 harness.html。
// 直接挂载 TaskCenter（8001 临时实例 AUTH_ENABLED=0），tab 由 URL ?tab= 指定。
import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import '../../index.css';
import TaskCenter, { type TaskCenterTab } from './TaskCenter';

const tab = (new URLSearchParams(location.search).get('tab') || 'new-task') as TaskCenterTab;
createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <div style={{ maxWidth: 1280, margin: '0 auto', padding: 16 }}>
      <TaskCenter initialTab={tab} />
    </div>
  </StrictMode>,
);
