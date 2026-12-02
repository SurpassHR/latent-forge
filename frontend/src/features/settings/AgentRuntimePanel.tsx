import { useQueryClient } from '@tanstack/react-query';
import { Badge, Button, EmptyState, Icon } from '@xmsthc/studio-ui';
import { useAgentStatus } from '../../api/hooks';
import { queryKeys } from '../../app/query';
import styles from './SettingsPage.module.css';

export function AgentRuntimePanel() {
  const client = useQueryClient();
  const status = useAgentStatus();
  const data = status.data;

  const refresh = async () => {
    await status.refetch();
    await client.invalidateQueries({ queryKey: queryKeys.agentStatus });
  };

  if (status.isLoading) {
    return <div className={styles.loading}>正在读取 Pi Agent 运行时…</div>;
  }
  if (status.isError || !data) {
    return (
      <EmptyState
        icon="warning"
        title="无法读取 Pi Agent 运行时"
        action={<Button onClick={() => void refresh()}>重试</Button>}
      >
        {status.error instanceof Error ? status.error.message : '服务端没有返回运行时状态。'}
      </EmptyState>
    );
  }

  const model = data.model;
  return (
    <div className={styles.panel}>
      <div className={styles.panelHead}>
        <div>
          <span className={styles.label}>PI AGENT / RUNTIME</span>
          <h2>Pi Agent 运行时</h2>
          <p>模型与凭据继承 Pi 全局配置；Studio 只读展示，不修改 ~/.pi/agent。</p>
        </div>
        <div className={styles.panelActions}>
          <Button icon="refresh" onClick={() => void refresh()}>刷新状态</Button>
        </div>
      </div>

      {!data.available && (
        <div className={styles.warning}>
          <Icon name="warning" size={15} />
          <div><strong>运行时不可用</strong><span>{data.error || '请检查 Pi Agent 安装和全局配置。'}</span></div>
        </div>
      )}

      <div className={styles.layout}>
        <section className={styles.providerColumn}>
          <div className={styles.sectionHead}><span className={styles.label}>RUNTIME</span><Badge tone={data.available ? 'accent' : 'danger'} dot>{data.available ? '可用' : '不可用'}</Badge></div>
          <div className={`${styles.providerCard} ${styles.providerActive}`}>
            <div><strong>Pi Agent</strong><Badge tone="accent">{data.runtime_version || 'runtime'}</Badge></div>
            <code>{data.runtime_path || 'pi_runtime/src/main.mjs'}</code>
            <span>Node {data.node_version || '—'} · 运行中 {data.running}</span>
          </div>
          <div className={`${styles.providerCard} ${styles.providerActive}`}>
            <div><strong>Shell</strong><Badge tone={data.shell_available ? 'accent' : 'warn'}>{data.shell_available ? '可用' : '禁用'}</Badge></div>
            <span>workspace 可写 · 项目其余只读 · 默认禁网</span>
          </div>
        </section>

        <section className={styles.modelColumn}>
          <div className={styles.sectionHead}>
            <div><span className={styles.label}>GLOBAL MODEL</span><h2>{data.model_name || '未选择模型'}</h2></div>
          </div>
          {model ? (
            <div className={`${styles.modelRow} ${styles.modelSelected}`}>
              <span className={styles.radio}><Icon name="check" size={11} /></span>
              <span className={styles.modelIdentity}>
                <strong>{model.model_name || model.model_id}</strong>
                <code>{model.provider_id}/{model.model_id}</code>
              </span>
              <Badge tone="accent">Pi 默认</Badge>
            </div>
          ) : (
            <p className={styles.empty}>Pi 没有返回可用模型。</p>
          )}
          <div className={styles.defaultBar}>
            <div>
              <span className={styles.label}>AGENT DIR</span>
              <code>{data.agent_dir || '~/.pi/agent'}</code>
            </div>
          </div>
          <div className={styles.form}>
            <p className={styles.hint}>
              在终端用 <code>pi --list-models</code> 查看模型、<code>pi auth check</code> 检查凭据；
              修改 <code>settings.json</code> 后新建 Studio 对话生效。
            </p>
            {data.warnings.length > 0 && (
              <div className={styles.warning}>
                <Icon name="warning" size={15} />
                <div>
                  <strong>Pi 配置警告</strong>
                  {data.warnings.map((warning) => <span key={warning}>{warning}</span>)}
                </div>
              </div>
            )}
          </div>
        </section>
      </div>
    </div>
  );
}
