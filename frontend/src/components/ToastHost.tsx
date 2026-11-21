import { Icon } from './Icon';
import { useStudioStore } from '../store/studio';
import styles from './ToastHost.module.css';

export function ToastHost() {
  const toasts = useStudioStore((state) => state.toasts);
  const dismiss = useStudioStore((state) => state.dismissToast);
  return (
    <div className={styles.host} aria-live="polite" aria-atomic="false">
      {toasts.map((toast) => (
        <div key={toast.id} className={`${styles.toast} ${styles[toast.tone]}`} role="status">
          <span className={styles.icon}>
            <Icon name={toast.tone === 'danger' ? 'warning' : toast.tone === 'success' ? 'check' : 'sparkles'} size={15} />
          </span>
          <span className={styles.message}>{toast.message}</span>
          {toast.action && (
            <button
              type="button"
              className={styles.action}
              onClick={async () => {
                await toast.action?.run();
                dismiss(toast.id);
              }}
            >
              {toast.action.label}
            </button>
          )}
          <button type="button" className={styles.close} onClick={() => dismiss(toast.id)} aria-label="关闭提示">
            <Icon name="close" size={13} />
          </button>
        </div>
      ))}
    </div>
  );
}
