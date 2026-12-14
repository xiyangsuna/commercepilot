import { MetricCard } from './shared';
import AnimatedNumber from './AnimatedNumber';

export default function KpiCard({ label, value, decimals = 0, suffix = '', hint }: { label: string; value: number; decimals?: number; suffix?: string; hint?: string; accent?: string }) {
  return <MetricCard title={label} value={<AnimatedNumber value={value} decimals={decimals} />} suffix={suffix} hint={hint} />;
}
