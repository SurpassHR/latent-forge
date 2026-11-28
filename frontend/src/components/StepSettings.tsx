import { useState, type ReactNode } from 'react';
import { StudioIcon } from '@xmsthc/studio-ui';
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
  const [open, setOpen] = useState(false);
  return (
    <section className={`${styles.panel} ${open ? styles.open : ''} ${className}`}>
      <button
        type="button"
        className={styles.toggle}
        aria-expanded={open}
        onClick={() => setOpen((current) => !current)}
      >
        <span>
          {eyebrow && <small>{eyebrow}</small>}
          <strong>{title || '步骤设置'}</strong>
        </span>
        <StudioIcon name={open ? 'chevron-down' : 'chevron-right'} size={14} />
      </button>
      {open && (
        <div className={styles.body}>
          {actions && <div className={styles.actions}>{actions}</div>}
          {children}
        </div>
      )}
    </section>
  );
}
