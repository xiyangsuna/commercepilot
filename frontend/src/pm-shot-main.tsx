import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { Toaster } from 'sonner';
import './index.css';
import { PmConnectorsAdmin } from './components/PmConnectorsAdmin.tsx';

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <div className="mx-auto max-w-[1400px] p-6">
      <PmConnectorsAdmin />
    </div>
    <Toaster richColors position="top-right" closeButton />
  </StrictMode>,
);
