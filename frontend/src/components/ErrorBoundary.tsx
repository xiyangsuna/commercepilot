import { Component, type ReactNode } from 'react';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';

/**
 * 运营端兜底边界：页面渲染异常时不白屏、不抛堆栈，给友好提示与恢复动作。
 * 原始错误只进控制台日志，供排查使用。
 */
export default class ErrorBoundary extends Component<
  { children: ReactNode; label?: string },
  { failed: boolean }
> {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  componentDidCatch(error: unknown) {
    console.warn('[ui] render error caught by boundary:', error);
  }

  render() {
    if (!this.state.failed) return this.props.children;
    return (
      <div className="page-shell">
        <Card className="mx-auto max-w-xl">
          <CardHeader>
            <CardTitle className="text-xl">这个页面暂时打不开</CardTitle>
            <CardDescription>
              {this.props.label ? `${this.props.label}加载时遇到了问题。` : '页面加载时遇到了问题。'}
              你的数据没有受影响，可以重试或刷新页面。
            </CardDescription>
          </CardHeader>
          <CardContent className="flex gap-3">
            <Button onClick={() => this.setState({ failed: false })}>重试</Button>
            <Button variant="outline" onClick={() => window.location.reload()}>刷新页面</Button>
          </CardContent>
        </Card>
      </div>
    );
  }
}
