import type { ButtonHTMLAttributes, HTMLAttributes, ReactNode, SelectHTMLAttributes } from 'react';
import styles from './ui.module.css';
import { Icon, type IconName } from './Icon';

type Tone = 'default' | 'accent' | 'warn' | 'danger';

export function Button({
  variant = 'ghost',
  size = 'md',
  icon,
  children,
  className = '',
  ...props
}: ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: 'primary' | 'accent' | 'ghost' | 'quiet' | 'danger';
  size?: 'md' | 'sm';
  icon?: IconName;
}) {
  return (
    <button
      className={`${styles.button} ${styles[variant]} ${size === 'sm' ? styles.small : ''} ${className}`}
      {...props}
    >
      {icon && <Icon name={icon} size={size === 'sm' ? 13 : 14} />}
      {children}
    </button>
  );
}

export function IconButton({
  icon,
  label,
  active = false,
  className = '',
  ...props
}: ButtonHTMLAttributes<HTMLButtonElement> & { icon: IconName; label: string; active?: boolean }) {
  return (
    <button
      type="button"
      className={`${styles.iconButton} ${active ? styles.active : ''} ${className}`}
      aria-label={label}
      title={label}
      {...props}
    >
      <Icon name={icon} size={16} />
    </button>
  );
}

export function Field({
  label,
  hint,
  children,
  className = '',
}: {
  label: string;
  hint?: string;
  children: ReactNode;
  className?: string;
}) {
  return (
    <label className={`${styles.field} ${className}`}>
      <span className={styles.fieldLabel}>
        {label}
        {hint && <span className={styles.hint}>{hint}</span>}
      </span>
      {children}
    </label>
  );
}

export function Select({ className = '', ...props }: SelectHTMLAttributes<HTMLSelectElement>) {
  return <select className={`${styles.select} ${className}`} {...props} />;
}

export function Badge({
  tone = 'default',
  dot = false,
  children,
  className = '',
}: {
  tone?: Tone;
  dot?: boolean;
  children: ReactNode;
  className?: string;
}) {
  const toneClass = { default: '', accent: styles.badgeAccent, warn: styles.badgeWarn, danger: styles.badgeDanger }[tone];
  return (
    <span className={`${styles.badge} ${toneClass} ${className}`}>
      {dot && <span className={styles.dot} />}
      {children}
    </span>
  );
}

export function Progress({ value, label }: { value: number; label?: string }) {
  return (
    <div className={styles.progress} role="progressbar" aria-label={label} aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(value * 100)}>
      <span style={{ width: `${Math.max(0, Math.min(100, value * 100))}%` }} />
    </div>
  );
}

export function Segmented<T extends string>({
  value,
  options,
  onChange,
  label,
}: {
  value: T;
  options: Array<{ value: T; label: string }>;
  onChange: (value: T) => void;
  label: string;
}) {
  return (
    <div className={styles.segmented} role="group" aria-label={label}>
      {options.map((option) => (
        <button
          type="button"
          key={option.value}
          className={`${styles.segment} ${value === option.value ? styles.segmentActive : ''}`}
          onClick={() => onChange(option.value)}
          aria-pressed={value === option.value}
        >
          {option.label}
        </button>
      ))}
    </div>
  );
}

export function EmptyState({
  icon,
  title,
  children,
  action,
  className = '',
}: {
  icon: IconName;
  title: string;
  children?: ReactNode;
  action?: ReactNode;
  className?: string;
}) {
  return (
    <div className={`${styles.empty} ${className}`}>
      <span className={styles.emptyIcon}><Icon name={icon} size={18} /></span>
      <span className={styles.emptyTitle}>{title}</span>
      {children && <div className={styles.emptyText}>{children}</div>}
      {action}
    </div>
  );
}

export function SectionTitle({ children, actions, ...props }: HTMLAttributes<HTMLDivElement> & { actions?: ReactNode }) {
  return (
    <div className={styles.sectionTitle} {...props}>
      <div>{children}</div>
      {actions}
    </div>
  );
}

export function Loading({ label = '正在读取…' }: { label?: string }) {
  return (
    <div className={styles.empty} role="status">
      <span className={styles.spinner} />
      <span className={styles.emptyText}>{label}</span>
    </div>
  );
}
