import type { ModalRuntimeStatus } from '../api/types';
import { Badge, Button } from '@xmsthc/studio-ui';
import styles from './ModalRuntimeCard.module.css';

const ACTIVE = ['preparing', 'deploying', 'starting_fizgig', 'stopping'];
const LABEL: Record<ModalRuntimeStatus['phase'], string> = {
  unconfigured: '未配置',
  stopped: '已停止',
  preparing: '准备令牌',
  deploying: '部署中',
  starting_fizgig: 'Fizgig 启动中',
  ready: '已就绪',
  stopping: '停止中',
  error: '启动失败',
};

function tone(phase: ModalRuntimeStatus['phase']) {
  if (phase === 'ready') return 'accent' as const;
  if (phase === 'error') return 'danger' as const;
  if (ACTIVE.includes(phase)) return 'warn' as const;
  return 'default' as const;
}

function autoStopText(status: ModalRuntimeStatus) {
  if (!status.auto_stop) return '自动释放已关闭；训练后需要手动停止 Modal';
  if (status.auto_stop_wait != null) return `队列已排空，约 ${status.auto_stop_wait} 秒后自动停止 Modal`;
  if (status.queue.pending_approval > 0) return '等待测试样例确认，暂不释放 GPU；确认或移除后会继续释放';
  return '训练全部结束后自动停止 Modal，释放 GPU；Volume 中的产物保留';
}

export function ModalRuntimeCard({
  status,
  busy = false,
  onConfigure,
  onStart,
  onStop,
}: {
  status?: ModalRuntimeStatus;
  busy?: boolean;
  onConfigure: () => void;
  onStart: () => void;
  onStop: () => void;
}) {
  if (!status) {
    return (
      <div className={styles.card}>
        <div className={styles.head}><span className={styles.label}>MODAL 启动（可选）</span><Badge dot>读取中</Badge></div>
        <p className={styles.hint}>正在读取 Modal 启动配置…</p>
      </div>
    );
  }
  const phase = status.phase;
  const active = ACTIVE.includes(phase);
  const launchable = status.configured && !status.owned && ['stopped', 'error', 'unconfigured'].includes(phase);
  return (
    <div className={styles.card}>
      <div className={styles.head}>
        <span className={styles.label}>MODAL 启动（可选）</span>
        <Badge tone={tone(phase)} dot>{LABEL[phase]}</Badge>
      </div>
      <p className={styles.detail}>{status.detail}</p>
      <div className={styles.meta}>
        <span>{status.app_name}</span><i />
        <span>{status.gpu}</span><i />
        <span>{status.min_containers ? '保活 1 卡' : '按需启动'}</span>
      </div>
      {status.error && phase === 'error' && status.error !== status.detail && <p className={styles.error}>{status.error}</p>}
      {!status.configured && (
        <p className={styles.error}>
          检查 modal-fizgig 目录、app.py 和 Modal CLI；本项目或 CLI 尚未找到。
        </p>
      )}
      <p className={styles.policy}>{autoStopText(status)}</p>
      {status.queue.queued > 0 && !status.queue.busy && phase !== 'ready' && (
        <p className={styles.waiting}>有 {status.queue.queued} 个训练在等待；启动后会自动继续。</p>
      )}
      <div className={styles.actions}>
        {phase === 'ready' && /^https?:\/\//i.test(status.fizgig_url) && (
          <a className={styles.link} href={status.fizgig_url} target="_blank" rel="noreferrer">
            打开 Fizgig <span>↗</span>
          </a>
        )}
        {launchable && (
          <Button size="sm" variant="accent" icon="play" onClick={onStart} disabled={busy || !status.configured}>
            启动 Modal + Fizgig
          </Button>
        )}
        {ACTIVE.includes(phase) && phase !== 'stopping' && (
          <Button size="sm" variant="danger" icon="close" onClick={onStop} disabled={busy}>
            取消启动
          </Button>
        )}
        {(phase === 'ready' || status.owned) && (
          <Button size="sm" variant="danger" icon="close" onClick={onStop} disabled={busy}>
            停止并释放
          </Button>
        )}
        <Button size="sm" icon="settings" onClick={onConfigure} disabled={busy || active}>Modal 配置（可选）</Button>
      </div>
      {status.logs.length > 0 && (
        <details className={styles.logs}>
          <summary>{status.logs.length} 行启动日志</summary>
          <pre>{status.logs.slice(-80).join('\n')}</pre>
        </details>
      )}
    </div>
  );
}
