import { motion } from 'framer-motion';
import NumberTicker from './NumberTicker';

export default function KpiCard({ label, value, decimals = 0, suffix = '', hint, accent = '#22d3ee' }: { label: string; value: number; decimals?: number; suffix?: string; hint?: string; accent?: string }) {
  return (
    <motion.div className="card p-4" initial={{ opacity: 0, y: 12 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.35 }}>
      <div className="text-xs text-slate-400">{label}</div>
      <div className="mt-1 text-3xl font-bold" style={{ color: accent }}><NumberTicker value={value} decimals={decimals} suffix={suffix} /></div>
      {hint && <div className="mt-1 text-xs text-slate-500">{hint}</div>}
    </motion.div>
  );
}
