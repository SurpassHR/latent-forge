import type { ReactNode } from 'react';
import styles from './StepSettings.module.css';

/**
 * A page's own settings drawer (审核检查器 / 标注检查器 / 数据集开始 …).
 *
 * It belongs to the page it configures, so pages render it inside their own
 * content flow instead of the shell parking it above the pipeline nav.
 */
export function StepSettings({
  eyebrow,
  title,
  actions,
  className = '',
  children,
}: {
  eyebrow?: string;
  title?: string;
  actions?: ReactNode;
  className?: string;
  children: ReactNode;
}) {
  return (
    <section className={`${styles.panel} ${className}`}>
      <header className={styles.head}>
        {eyebrow && <small>{eyebrow}</small>}
        <strong>{title || '步骤设置'}</strong>
      </header>
      <div className={styles.body}>
        {actions && <div className={styles.actions}>{actions}</div>}
        {children}
      </div>
    </section>
  );
}
