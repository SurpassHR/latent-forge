import type { ReactNode } from 'react';
import { Progress } from './ui';
import styles from './CommandBar.module.css';

export function CommandBar({
  left,
  center,
  actions,
  progress,
}: {
  left?: ReactNode;
  center?: ReactNode;
  actions?: ReactNode;
  progress?: number;
}) {
  return (
    <div className={styles.bar}>
      <div className={styles.side}>{left}</div>
      <div className={styles.center}>
        {progress !== undefined && <Progress value={progress} label="当前阶段进度" />}
        {center && <span className={styles.centerText}>{center}</span>}
      </div>
      <div className={styles.actions}>{actions}</div>
    </div>
  );
}
