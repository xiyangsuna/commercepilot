import { useEffect, useState } from 'react';
import { animate, useReducedMotion } from 'framer-motion';

/**
 * deep2-dynamic（R 线）：数字滚动动画。
 * 借用 framer-motion（MIT，项目既有依赖）的 animate() 缓动引擎，
 * 不自研动画轮子；prefers-reduced-motion 时直达新值。
 */
export default function AnimatedNumber({
  value,
  decimals = 0,
  durationMs = 600,
  animateOnMount = true,
  className,
}: {
  value: number;
  decimals?: number;
  durationMs?: number;
  animateOnMount?: boolean;
  className?: string;
}) {
  const reduced = useReducedMotion();
  const [display, setDisplay] = useState(animateOnMount ? 0 : value);

  useEffect(() => {
    if (reduced) { setDisplay(value); return; }
    const controls = animate(display, value, {
      duration: durationMs / 1000,
      ease: [0.22, 1, 0.36, 1],
      onUpdate: (v) => setDisplay(v),
    });
    return () => controls.stop();
    // display 为动画起点快照，仅 value 变化时重启。
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [value, durationMs, reduced]);

  return (
    <span className={className} data-animated-number={value}>
      {display.toFixed(decimals)}
    </span>
  );
}
