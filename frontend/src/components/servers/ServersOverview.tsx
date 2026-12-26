import type React from 'react';
import type {
  ColabAcceleratorOption,
  ModalGpuOption,
  ServerInstance,
  ServerKind,
} from '../../types/flow';
import { FilterSelect } from '../FilterSelect';
import { MaterialIcon } from '../MaterialIcon';
import {
  colabOptionsForSelect,
  colabSessionSummary,
  fizgigDeployKind,
  formatMbToGb,
  gpuOptionsForSelect,
  instanceSummaryEndpoint,
  KIND_META,
  KIND_ORDER,
  openableWebUrl,
  STATUS_LABELS,
  type ServerPatch,
} from './serverConfigDefaults';

interface ServersOverviewProps {
  servers: ServerInstance[];
  gpuCatalog: ModalGpuOption[];
  colabCatalog: ColabAcceleratorOption[];
  onTest: (id: string) => Promise<void> | void;
  onTogglePower: (id: string) => Promise<void> | void;
  onRelease?: (id: string) => Promise<void> | void;
  onConfirmDriveAuth?: (id: string) => Promise<void> | void;
  onSelect: (id: string) => Promise<void> | void;
  onUpdate: (id: string, patch: ServerPatch) => Promise<void> | void;
  openCreateFor: (kind: ServerKind) => void;
  setActiveTab: (next: 'all' | ServerKind) => void;
  setSelectedByKind: React.Dispatch<React.SetStateAction<Partial<Record<ServerKind, string>>>>;
  setLogModalServerId: React.Dispatch<React.SetStateAction<string | null>>;
}

export const ServersOverview: React.FC<ServersOverviewProps> = ({
  servers,
  gpuCatalog,
  colabCatalog,
  onTest,
  onTogglePower,
  onRelease,
  onConfirmDriveAuth,
  onSelect,
  onUpdate,
  openCreateFor,
  setActiveTab,
  setSelectedByKind,
  setLogModalServerId,
}) => {
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
      {KIND_ORDER.map((kind) => {
        const meta = KIND_META[kind];
        const items = servers.filter((s) => s.kind === kind);
        const activeItem = items.find((s) => s.active) || items[0];
        const kindOnline = items.filter((s) => s.status === 'online').length;
        return (
          <section key={kind} className="server-overview-group" aria-label={meta.title}>
            <div className="server-overview-head">
              <div>
                <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                  <span className="server-kicker">{meta.kicker}</span>
                  <h3 style={{ margin: 0, fontFamily: 'var(--font-display)', fontSize: 16, fontWeight: 600 }}>
                    {meta.title}
                  </h3>
                  <span className="forge-micro-badge">
                    在线 {kindOnline}/{items.length}
                  </span>
                  {activeItem && (
                    <span className="forge-micro-badge captioned">当前：{activeItem.name}</span>
                  )}
                </div>
                <p style={{ margin: '4px 0 0', fontSize: 12, color: 'rgba(255,255,255,0.56)' }}>
                  {meta.subtitle}
                </p>
              </div>

              <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                <button
                  type="button"
                  className="server-config-btn"
                  onClick={() => items.forEach((s) => onTest(s.id))}
                >
                  <MaterialIcon name="refresh" size={14} />
                  <span>检测全部</span>
                </button>
                <button
                  type="button"
                  className="server-config-btn"
                  onClick={() => openCreateFor(kind)}
                >
                  <MaterialIcon name="add" size={14} />
                  <span>新增</span>
                </button>
                <button
                  type="button"
                  className="server-config-btn active"
                  onClick={() => {
                    setActiveTab(kind);
                    if (activeItem) {
                      setSelectedByKind((prev) => ({ ...prev, [kind]: activeItem.id }));
                    }
                  }}
                >
                  <MaterialIcon name="tune" size={14} />
                  <span>管理多实例配置</span>
                </button>
              </div>
            </div>

            {/* Instance Status List (every instance in this category) */}
            <div className="server-overview-list">
              {items.length === 0 && (
                <div
                  style={{
                    padding: '16px 18px',
                    borderRadius: 12,
                    border: '1px dashed rgba(255,255,255,0.12)',
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'space-between',
                    gap: 12,
                    flexWrap: 'wrap',
                    fontSize: 12.5,
                    color: 'rgba(255,255,255,0.58)',
                  }}
                >
                  <span>
                    {kind === 'colab'
                      ? '尚未添加 Google Colab 实例。添加后可检测 google-colab-cli 认证并申请/释放 T4 / L4 / A100 / H100 / TPU。'
                      : `尚未添加 ${meta.title} 实例。`}
                  </span>
                  <button
                    type="button"
                    className="server-config-btn active"
                    onClick={() => openCreateFor(kind)}
                  >
                    <MaterialIcon name="add" size={14} />
                    <span>{kind === 'colab' ? '新增 Google Colab 实例' : `新增 ${meta.title} 实例`}</span>
                  </button>
                </div>
              )}
              {items.map((srv) => {
                const st = STATUS_LABELS[srv.status];
                return (
                  <div key={srv.id} className={`server-overview-row ${srv.active ? 'active' : ''}`}>
                    <div style={{ display: 'flex', flexDirection: 'column', gap: 4, minWidth: 0, flex: 1 }}>
                      <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                        <span className={`status-dot ${srv.status}`} />
                        <strong style={{ fontSize: 13.5 }}>{srv.name}</strong>
                        <span style={{ fontSize: 11.5, color: st.color, fontWeight: 500 }}>
                          {st.label}
                        </span>
                        {srv.active && <span className="forge-micro-badge captioned">当前</span>}
                        {srv.tokenSet && <span className="forge-micro-badge">令牌</span>}
                        {srv.gpu && <span className="forge-micro-badge">{srv.gpu}</span>}
                        {(srv.kind === 'modal' || srv.kind === 'colab') && srv.runtime?.device && (
                          <span
                            className={`forge-micro-badge ${
                              srv.runtime.deviceMatches === false ? 'warn' : 'hr'
                            }`}
                          >
                            {srv.runtime.deviceMatches === false
                              ? `实际: ${srv.runtime.device}（与配置不符）`
                              : `实际: ${srv.runtime.device}`}
                          </span>
                        )}
                        {srv.kind === 'modal' && srv.runtime?.appState === 'deployed' && srv.runtime?.activeContainers === 0 && (
                          <span className="forge-micro-badge">已部署 · 休眠 (0 容器)</span>
                        )}
                        {srv.kind === 'modal' && typeof srv.runtime?.activeContainers === 'number' && srv.runtime.activeContainers > 0 && (
                          <span className="forge-micro-badge hr">活跃容器 {srv.runtime.activeContainers}</span>
                        )}
                        {srv.kind === 'fizgig' && (() => {
                          const deploy = fizgigDeployKind(srv);
                          if (deploy === 'colab') {
                            return (
                              <>
                                <span className="forge-micro-badge captioned">Google Colab</span>
                                {srv.runtime?.driveMounted && (
                                  <span className="forge-micro-badge hr">Drive 缓存</span>
                                )}
                              </>
                            );
                          }
                          if (deploy === 'modal') {
                            return <span className="forge-micro-badge">Modal</span>;
                          }
                          return <span className="forge-micro-badge">本机 / SSH</span>;
                        })()}
                        {srv.kind === 'colab' && srv.runtime?.authenticated === true && (
                          <span className="forge-micro-badge captioned">已认证</span>
                        )}
                        {srv.runtime?.keepalive && (
                          <span
                            className="forge-micro-badge"
                            style={{
                              background: 'rgba(253,214,99,0.12)',
                              borderColor: 'rgba(253,214,99,0.38)',
                              color: '#fdd663',
                            }}
                            title={srv.runtime.keepaliveReason || '空闲自动停止与训练结束自动释放已拦截'}
                          >
                            ● 保留资源
                          </span>
                        )}
                        {srv.kind === 'colab' && srv.runtime?.authenticated === false && (
                          <span className="forge-micro-badge warn">未登录</span>
                        )}
                        {srv.kind === 'colab' && (() => {
                          const sInfo = colabSessionSummary(srv);
                          if (!sInfo.known) return null;
                          if (sInfo.hasActive) {
                            return (
                              <span
                                className="forge-micro-badge"
                                style={{
                                  background: 'rgba(242,139,130,0.16)',
                                  borderColor: 'rgba(242,139,130,0.45)',
                                  color: '#f28b82',
                                  fontWeight: 500,
                                }}
                                title={sInfo.sessions.join('\n') || '远端存在计费中的 Colab 会话'}
                              >
                                ● 有活动会话{sInfo.count > 0 ? ` (${sInfo.count})` : ''}
                              </span>
                            );
                          }
                          return (
                            <span
                              className="forge-micro-badge"
                              style={{
                                color: 'rgba(255,255,255,0.5)',
                              }}
                            >
                              ○ 无活动会话
                            </span>
                          );
                        })()}
                        {srv.kind === 'colab' && srv.runtime?.usageInfo?.balance != null && (
                          <span className="forge-micro-badge">
                            余额 {srv.runtime.usageInfo.balance.toFixed(2)} CU
                          </span>
                        )}
                        {srv.kind === 'colab' &&
                          srv.runtime?.usageInfo?.rateHourly != null &&
                          srv.runtime.usageInfo.rateHourly > 0 && (
                            <span className="forge-micro-badge warn">
                              当前 {srv.runtime.usageInfo.rateHourly.toFixed(2)} CU/h
                            </span>
                          )}
                        {srv.kind === 'colab' && srv.status === 'online' && srv.runtime?.resources?.vram_total_mb ? (
                          <span className="forge-micro-badge">
                            VRAM {formatMbToGb(srv.runtime.resources.vram_used_mb)} / {formatMbToGb(srv.runtime.resources.vram_total_mb)}
                          </span>
                        ) : null}
                        {srv.kind === 'colab' && srv.status === 'online' && srv.runtime?.resources?.ram_total_mb ? (
                          <span className="forge-micro-badge">
                            RAM {formatMbToGb(srv.runtime.resources.ram_used_mb)} / {formatMbToGb(srv.runtime.resources.ram_total_mb)}
                          </span>
                        ) : null}
                        {srv.modelName && <span className="forge-micro-badge">{srv.modelName}</span>}
                      </div>
                      <div style={{ fontSize: 12, color: 'rgba(255,255,255,0.56)', display: 'flex', gap: 12, flexWrap: 'wrap' }}>
                        <span>{instanceSummaryEndpoint(srv)}</span>
                        {srv.latencyMs != null && <span>延迟 {srv.latencyMs}ms</span>}
                      </div>
                      {srv.kind === 'colab' && (srv.runtime?.activeSessions?.length ?? 0) > 0 && (
                        <div
                          style={{
                            fontSize: 11.5,
                            color:
                              srv.status === 'offline' ||
                              srv.runtime!.activeSessions!.some((s) => s.startsWith('[?]'))
                                ? '#fdd663'
                                : 'rgba(167, 243, 208, 0.85)',
                            fontFamily: 'ui-monospace, SFMono-Regular, Menlo, monospace',
                            wordBreak: 'break-all',
                          }}
                        >
                          活动会话：{srv.runtime!.activeSessions!.join(' | ')}
                        </div>
                      )}
                      {(srv.kind === 'modal' || srv.kind === 'colab') &&
                        (srv.status === 'starting' ||
                          srv.status === 'stopping' ||
                          Boolean(srv.runtime?.error) ||
                          (srv.kind === 'modal' && Boolean(srv.runtime?.skippedHttpProbe && srv.runtime?.detail)) ||
                          (srv.kind === 'colab' && Boolean(srv.runtime?.authHint || srv.runtime?.detail))) && (
                          <div
                            className={`modal-runtime-detail ${
                              srv.runtime?.error || srv.runtime?.authenticated === false ? 'error' : 'busy'
                            }`}
                          >
                            {srv.runtime?.error || srv.runtime?.authHint || srv.runtime?.detail || st.label}
                          </div>
                        )}
                      {srv.kind === 'colab' && (
                        <div style={{ display: 'flex', alignItems: 'center', gap: 10, marginTop: 4, flexWrap: 'wrap' }}>
                          <FilterSelect
                            className="gpu-pill"
                            ariaLabel={`选择 ${srv.name} Colab 算力规格`}
                            disabled={srv.status === 'starting' || srv.status === 'stopping'}
                            value={srv.gpu || 'T4 (16GB)'}
                            onChange={(val) => onUpdate(srv.id, { gpu: val })}
                            options={colabOptionsForSelect(colabCatalog, srv.gpu).map((opt) => ({
                              value: opt.value,
                              label: opt.label,
                            }))}
                          />
                          <label style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 11.5 }}>
                            <input
                              type="checkbox"
                              checked={srv.autoStopIdle ?? true}
                              onChange={(e) => onUpdate(srv.id, { autoStopIdle: e.target.checked })}
                            />
                            <span>空闲自动停止</span>
                          </label>
                        </div>
                      )}
                      {srv.kind === 'modal' && (
                        <div style={{ display: 'flex', alignItems: 'center', gap: 10, marginTop: 4, flexWrap: 'wrap' }}>
                          <FilterSelect
                            className="gpu-pill"
                            ariaLabel={`选择 ${srv.name} GPU 规格`}
                            disabled={srv.status === 'starting' || srv.status === 'stopping'}
                            value={srv.gpu || 'L40S (48GB)'}
                            onChange={(val) => onUpdate(srv.id, { gpu: val })}
                            options={gpuOptionsForSelect(gpuCatalog, srv.gpu).map((opt) => ({
                              value: opt.value,
                              label: opt.label,
                            }))}
                          />
                          <label style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 11.5 }}>
                            <input
                              type="checkbox"
                              checked={srv.autoStopIdle ?? true}
                              onChange={(e) => onUpdate(srv.id, { autoStopIdle: e.target.checked })}
                            />
                            <span>空闲自动停止</span>
                          </label>
                        </div>
                      )}
                    </div>

                    <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                      {!srv.active && (
                        <button
                          type="button"
                          className="server-config-btn"
                          onClick={() => onSelect(srv.id)}
                        >
                          设为当前
                        </button>
                      )}
                      <button
                        type="button"
                        className="server-config-btn"
                        onClick={() => onTest(srv.id)}
                      >
                        检测
                      </button>
                      {(srv.kind === 'colab' || srv.kind === 'modal') && (
                        <button
                          type="button"
                          className="server-config-btn"
                          onClick={() => setLogModalServerId(srv.id)}
                          title={srv.kind === 'colab' ? '查看 Colab CLI 日志' : '查看运行日志'}
                        >
                          <MaterialIcon name="terminal" size={14} />
                          <span>日志</span>
                        </button>
                      )}
                      {(() => {
                        const webUrl = openableWebUrl(srv);
                        if (!webUrl) return null;
                        return (
                          <a
                            href={webUrl}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="server-config-btn"
                            style={{ textDecoration: 'none', color: '#a8c7fa' }}
                            title={`在新标签页打开 ${webUrl}`}
                          >
                            <MaterialIcon name="open_in_new" size={14} />
                            <span>{srv.kind === 'colab' ? (srv.runtime?.fizgigReady ? '打开 Fizgig' : '打开 Colab') : '打开 Web'}</span>
                          </a>
                        );
                      })()}
                      {srv.kind === 'colab' &&
                        onConfirmDriveAuth &&
                        srv.runtime?.driveAuthWaiting && (
                          <button
                            type="button"
                            className="server-config-btn"
                            style={{
                              background: '#a8c7fa',
                              color: '#062e6f',
                              borderColor: 'transparent',
                              fontWeight: 600,
                            }}
                            title="在浏览器完成 Google Drive 授权后点击继续挂载"
                            onClick={() => onConfirmDriveAuth(srv.id)}
                          >
                            <MaterialIcon name="check_circle" size={14} />
                            <span>我已授权，继续挂载</span>
                          </button>
                        )}
                      {srv.kind === 'colab' &&
                        onRelease &&
                        colabSessionSummary(srv).hasActive &&
                        srv.status !== 'online' &&
                        srv.status !== 'starting' &&
                        srv.status !== 'stopping' && (
                          <button
                            type="button"
                            className="server-config-btn"
                            style={{
                              background: 'rgba(242,139,130,0.2)',
                              color: '#f28b82',
                              borderColor: 'rgba(242,139,130,0.45)',
                              fontWeight: 500,
                            }}
                            title="立即停止并释放远端计费中的 Colab 会话"
                            onClick={() => onRelease(srv.id)}
                          >
                            <MaterialIcon name="stop_circle" size={14} />
                            <span>释放会话</span>
                          </button>
                        )}
                      {(srv.kind === 'modal' || srv.kind === 'colab' || srv.kind === 'fizgig') && (
                        <button
                          type="button"
                          className="server-config-btn"
                          disabled={(srv.kind === 'modal' || srv.kind === 'colab') && srv.status === 'stopping'}
                          style={{
                            background:
                              srv.status === 'online' || srv.status === 'starting'
                                ? 'rgba(242,139,130,0.2)'
                                : srv.status === 'stopping'
                                ? 'rgba(253,214,99,0.16)'
                                : '#fff',
                            color:
                              srv.status === 'online' || srv.status === 'starting'
                                ? '#f28b82'
                                : srv.status === 'stopping'
                                ? '#fdd663'
                                : '#000',
                            borderColor: 'transparent',
                            fontWeight: 500,
                          }}
                          onClick={() => onTogglePower(srv.id)}
                        >
                          {srv.kind === 'modal' || srv.kind === 'colab'
                            ? srv.status === 'online'
                              ? '停止释放'
                              : srv.status === 'starting'
                              ? '取消停止'
                              : srv.status === 'stopping'
                              ? '停止中…'
                              : '唤醒启动'
                            : srv.status === 'online'
                            ? '停止释放'
                            : '唤醒启动'}
                        </button>
                      )}
                      <button
                        type="button"
                        className="server-config-btn"
                        onClick={() => {
                          setActiveTab(kind);
                          setSelectedByKind((prev) => ({ ...prev, [kind]: srv.id }));
                        }}
                      >
                        <MaterialIcon name="tune" size={14} />
                        <span>配置</span>
                      </button>
                    </div>
                  </div>
                );
              })}
            </div>
          </section>
        );
      })}
    </div>
  );
};
