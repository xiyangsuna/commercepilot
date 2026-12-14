import { StrictMode, useEffect, useState } from 'react';
import { createRoot } from 'react-dom/client';
import './index.css';
import OfficePack from './components/OfficePack';

function Shot() {
  const [ready, setReady] = useState(false);
  useEffect(() => {
    fetch('http://127.0.0.1:8002/api/auth/login', {
      method: 'POST', credentials: 'include',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ username: 'admin', password: 'test-admin-password' }),
    }).then(() => setReady(true)).catch(() => setReady(true));
  }, []);
  if (!ready) return <p>登录中…</p>;
  return <div style={{ padding: 16 }}><OfficePack /></div>;
}

createRoot(document.getElementById('root')!).render(<StrictMode><Shot /></StrictMode>);
