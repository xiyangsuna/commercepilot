import { MetricCard } from './shared';

export default function KpiCard({ label, value, decimals = 0, suffix = '', hint }: { label: string; value: number; decimals?: number; suffix?: string; hint?: string; accent?: string }) {
  return <MetricCard title={label} value={value.toFixed(decimals)} suffix={suffix} hint={hint} />;
}
