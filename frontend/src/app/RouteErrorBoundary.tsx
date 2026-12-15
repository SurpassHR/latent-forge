import { useEffect } from 'react';
import { isRouteErrorResponse, useRouteError } from 'react-router-dom';
import { Badge, Button, Icon } from '@xmsthc/studio-ui';
import { isChunkLoadError } from './lazyRoute';
import styles from './RouteErrorBoundary.module.css';

export function RouteErrorBoundary({ onReload }: { onReload?: () => void } = {}) {
  const error = useRouteError();
  const chunkError = isChunkLoadError(error);
  const status = isRouteErrorResponse(error) && typeof error.status === 'number' ? error.status : null;

  useEffect(() => {
    console.error('[RouteErrorBoundary] 未捕获的路由错误', error);
  }, [error]);

  const reload = onReload ?? (() => window.location.reload());

  return (
    <main className={styles.page} role="alert" aria-labelledby="route-error-title">
      <section className={styles.card}>
        <div className={styles.topline}>
          <span className={styles.brand}>
            <Icon name="sparkles" size={14} />
            Latent Forge Studio
          </span>
          <Badge tone={chunkError ? 'warn' : 'danger'} dot>
            {chunkError ? '资源版本不匹配' : status ? `错误 ${status}` : '页面异常'}
          </Badge>
        </div>

        <div className={styles.iconWrap} aria-hidden="true">
          <Icon name={chunkError ? 'refresh' : 'warning'} size={24} />
        </div>

        <p className={styles.eyebrow}>ROUTE LOAD ERROR</p>
        <h1 id="route-error-title" className={styles.title}>
          {chunkError ? '页面资源已更新或加载失败' : '页面暂时无法显示'}
        </h1>
        <p className={styles.lead}>
          {chunkError
            ? '当前标签页可能仍在引用旧版本的页面脚本，无法取得已经更新的资源。'
            : '这个页面在加载或切换时遇到了未处理的错误。'}
        </p>

        <div className={styles.reason}>
          <Icon name="help" size={15} />
          <p>
            {chunkError
              ? '常见原因是 Studio 前端刚刚重新构建，旧标签页请求的带哈希 chunk 已被新版本替换。刷新页面会获取最新的 index.html 和资源；数据集、队列与训练任务不会受影响。'
              : '刷新页面通常可以恢复。如果问题持续出现，请查看浏览器控制台或服务端日志；未保存的编辑内容可能需要重新填写。'}
          </p>
        </div>

        <div className={styles.actions}>
          <Button variant="accent" icon="refresh" onClick={reload}>
            刷新页面
          </Button>
        </div>
        <p className={styles.footnote}>如果刚刚触发过前端构建，请等待构建完成后再重试。</p>
      </section>
    </main>
  );
}
