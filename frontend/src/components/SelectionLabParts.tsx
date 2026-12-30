// 批 3b 巨型文件拆分：SelectionLab 的小型子组件（只导出组件）。
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Slider } from '@/components/ui/slider';
import { FormField, percent } from './shared';
import { loadSession } from '../auth';

export function CostConfirmAction({ onNavigateCosts }: { onNavigateCosts: () => void }) {
  if (loadSession()?.user.role === 'admin') {
    return <Button size="sm" onClick={onNavigateCosts}>去管理后台确认成本</Button>;
  }
  return <span className="text-sm text-muted-foreground">成本确认在管理后台（商家成本配置），请联系管理员确认后重算。</span>;
}
export function NumberField({ label, value, onChange, min = 0, step = 1, prefix }: { label: string; value: number; onChange: (value: number) => void; min?: number; step?: number; prefix?: string }) {
  return (
    <FormField label={label}>
      <div className="relative">
        {prefix && <span className="absolute left-3 top-2 text-sm text-muted-foreground">{prefix}</span>}
        <Input
          type="number"
          min={min}
          step={step}
          value={Number.isFinite(value) ? value : ''}
          className={prefix ? 'pl-7' : undefined}
          onChange={(event) => onChange(event.target.value === '' ? 0 : Number(event.target.value))}
        />
      </div>
    </FormField>
  );
}
export function RateField({ label, value, max, step, onChange }: { label: string; value: number; max: number; step: number; onChange: (value: number) => void }) {
  return (
    <FormField label={label} hint={percent(value)}>
      <Slider min={0} max={max} step={step} value={[value]} onValueChange={([next]) => onChange(next)} />
    </FormField>
  );
}
