import { useEffect, useRef, useState } from 'react';
import { Badge, Button } from '@xmsthc/studio-ui';
import styles from './RuntimesPage.module.css';

export interface InstanceStatusItem {
  id: string;
  name: string;
  url?: string;
  href?: string;
  configured?: boolean;
}

export interface InstanceProbeResult {
  reachable: boolean;
  detail?: string;
  url?: string;
}

type ProbeStatus = 'unknown' | 'checking' | 'online' | 'offline' | 'unconfigured';

interface ProbeState {
  status: ProbeStatus;
  detail?: string;
  url?: string;
}

interface InstanceStatusListProps {
  items: InstanceStatusItem[];
  activeId?: string;
  probe: (instanceId: string) => Promise<InstanceProbeResult>;
  label?: string;
  onlineLabel?: string;
  offlineLabel?: string;
  linkLabel?: string;
  autoProbe?: boolean;
}

const STATUS_TONE: Record<ProbeStatus, 'accent' | 'danger' | 'warn' | 'default'> = {
  unknown: 'default',
  checking: 'warn',
  online: 'accent',
  offline: 'danger',
  unconfigured: 'default',
};

export function InstanceStatusList({
  items,
  activeId,
  probe,
  label = '实例在线状态',
  onlineLabel = '在线',
  offlineLabel = '离线',
  linkLabel = '打开',
  autoProbe = true,
}: InstanceStatusListProps) {
  const [states, setStates] = useState<Record<string, ProbeState>>({});
  const [checking, setChecking] = useState(false);
  const generation = useRef(0);
  const probeRef = useRef(probe);
  probeRef.current = probe;
  const key = items
    .map((item) => `${item.id}:${item.url ?? ''}:${item.configured ?? true}`)
    .join('|');

  const probeOne = async (item: InstanceStatusItem, run: number) => {
    if (item.configured === false) {
      if (run !== generation.current) return;
      setStates((current) => ({
        ...current,
        [item.id]: { status: 'unconfigured', detail: '未填写连接地址', url: item.url },
      }));
      return;
    }
    setStates((current) => ({
      ...current,
      [item.id]: { status: 'checking', detail: '正在检测…', url: item.url },
    }));
    try {
      const result = await probeRef.current(item.id);
      if (run !== generation.current) return;
      setStates((current) => ({
        ...current,
        [item.id]: {
          status: result.reachable ? 'online' : 'offline',
          detail: result.detail || '',
          url: result.url || item.url,
        },
      }));
    } catch (error) {
      if (run !== generation.current) return;
      setStates((current) => ({
        ...current,
        [item.id]: {
          status: 'offline',
          detail: error instanceof Error ? error.message : '检测失败',
          url: item.url,
        },
      }));
    }
  };

  const probeAll = async () => {
    const run = ++generation.current;
    setChecking(true);
    await Promise.all(items.map((item) => probeOne(item, run)));
    if (run === generation.current) setChecking(false);
  };

  useEffect(() => {
    if (!autoProbe || items.length === 0) return;
    void probeAll();
    return () => { generation.current += 1; };
    // Re-probe when the instance set or an address changes; the probe callback
    // is read through a ref so an inline callback does not restart the effect.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key, autoProbe]);

  const online = items.filter((item) => states[item.id]?.status === 'online').length;
  const pending = autoProbe && items.some((item) => {
    const status = states[item.id]?.status;
    return status === 'checking' || status === 'unknown'
      || (!status && item.configured !== false);
  });

  return (
    <section className={styles.instanceStatus} aria-label={label}>
      <div className={styles.instanceHead}>
        <div>
          <span className={styles.kicker}>{label}</span>
          <span className={styles.instanceSummary}>
            {checking || pending ? '检测中…' : `${online}/${items.length} ${onlineLabel}`}
          </span>
        </div>
        <Button size="sm" icon="refresh" onClick={() => void probeAll()} disabled={checking}>
          检测全部
        </Button>
      </div>
      <div className={styles.instanceList}>
        {items.map((item) => {
          const state = states[item.id];
          const status = state?.status ?? (item.configured === false ? 'unconfigured' : 'unknown');
          const statusLabel = status === 'online' ? onlineLabel
            : status === 'offline' ? offlineLabel
            : status === 'checking' ? '检测中'
            : status === 'unconfigured' ? '未配置'
            : '待检测';
          return (
            <div
              key={item.id}
              className={`${styles.instanceRow} ${item.id === activeId ? styles.instanceCurrent : ''}`}
            >
              <div className={styles.instanceInfo}>
                <div className={styles.instanceTitle}>
                  <strong>{item.name}</strong>
                  {item.id === activeId && <Badge tone="accent">当前</Badge>}
                </div>
                <code className={styles.instanceUrl} title={state?.url || item.url || ''}>
                  {state?.url || item.url || '未填写地址'}
                </code>
                {state?.detail && (
                  <span className={styles.instanceDetail} title={state.detail}>{state.detail}</span>
                )}
              </div>
              <div className={styles.instanceTail}>
                {item.href && (
                  <a
                    className={styles.instanceLink}
                    href={item.href}
                    target="_blank"
                    rel="noreferrer"
                    title={`${linkLabel} ${item.name}`}
                  >
                    {linkLabel} ↗
                  </a>
                )}
                <Badge tone={STATUS_TONE[status]} dot>{statusLabel}</Badge>
              </div>
            </div>
          );
        })}
      </div>
    </section>
  );
}
