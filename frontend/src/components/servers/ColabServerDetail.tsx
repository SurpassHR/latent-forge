import type React from 'react';
import { apiClient } from '../../services/apiClient';
import type {
  ColabAcceleratorOption,
  ColabServerConfig,
  FizgigServerConfig,
  ServerInstance,
  ServerKind,
} from '../../types/flow';
import { FilterSelect } from '../FilterSelect';
import { MaterialIcon } from '../MaterialIcon';
import { colabAccelOptionLabel, formatColabEstHours, formatMbToGb } from './serverConfigDefaults';

interface ColabServerDetailProps {
  selected: ServerInstance;
  servers: ServerInstance[];
  draftName: string;
  setDraftName: React.Dispatch<React.SetStateAction<string>>;
  colabDraft: ColabServerConfig;
  setColabDraft: React.Dispatch<React.SetStateAction<ColabServerConfig>>;
  colabCatalog: ColabAcceleratorOption[];
  colabSessionBusy: string;
  setColabSessionBusy: React.Dispatch<React.SetStateAction<string>>;
  colabSessionError: string;
  setColabSessionError: React.Dispatch<React.SetStateAction<string>>;
  setActiveTab: (next: 'all' | ServerKind) => void;
  setSelectedByKind: React.Dispatch<React.SetStateAction<Partial<Record<ServerKind, string>>>>;
}

export const ColabServerDetail: React.FC<ColabServerDetailProps> = ({
  selected,
  servers,
  draftName,
  setDraftName,
  colabDraft,
  setColabDraft,
  colabCatalog,
  colabSessionBusy,
  setColabSessionBusy,
  colabSessionError,
  setColabSessionError,
  setActiveTab,
  setSelectedByKind,
}) => {
  return (
    <div className="server-form-sections">
      <div className="server-section-block">
        <div className="server-kicker">01 · COLAB CLI & SESSION</div>
        <div className="server-config-grid">
          <label className="server-config-field">
            <span>实例名称</span>
            <input
              className="server-config-input"
              value={draftName}
              onChange={(e) => setDraftName(e.target.value)}
            />
          </label>
          <label className="server-config-field">
            <span>会话名 (session_name)</span>
            <input
              className="server-config-input"
              value={colabDraft.session_name}
              onChange={(e) =>
                setColabDraft((p) => ({ ...p, session_name: e.target.value }))
              }
              placeholder="latent-forge"
            />
          </label>
          <label className="server-config-field">
            <span>认证模式 (auth_mode)</span>
            <FilterSelect
              className="form-field"
              ariaLabel="配置 Colab 认证模式"
              value={colabDraft.auth_mode}
              onChange={(val) =>
                setColabDraft((p) => ({
                  ...p,
                  auth_mode: val === 'adc' ? 'adc' : 'oauth2',
                }))
              }
              options={[
                { value: 'oauth2', label: 'oauth2（浏览器 OAuth 登录）' },
                { value: 'adc', label: 'adc（gcloud Application Default Credentials）' },
              ]}
            />
          </label>
          <label className="server-config-field">
            <span>Colab CLI 路径</span>
            <input
              className="server-config-input"
              value={colabDraft.cli_path}
              onChange={(e) =>
                setColabDraft((p) => ({ ...p, cli_path: e.target.value }))
              }
              placeholder="留空自动查找 colab"
            />
          </label>
        </div>
      </div>

      <div className="server-section-block">
        <div className="server-kicker">02 · 算力规格与释放策略</div>
        <div className="server-config-grid">
          <label className="server-config-field">
            <span>加速器规格 (accelerator)</span>
            <FilterSelect
              className="form-field"
              ariaLabel="配置 Colab 加速器规格"
              value={colabDraft.accelerator}
              onChange={(val) =>
                setColabDraft((p) => ({ ...p, accelerator: val }))
              }
              options={colabCatalog.map((opt) => ({
                value: opt.id,
                label: colabAccelOptionLabel(opt),
              }))}
            />
          </label>
          <label className="server-config-field">
            <span>空闲等待（分钟）</span>
            <input
              type="number"
              min={0}
              max={1440}
              className="server-config-input"
              value={colabDraft.idle_timeout_minutes}
              onChange={(e) =>
                setColabDraft((p) => ({
                  ...p,
                  idle_timeout_minutes: Math.max(0, Number(e.target.value) || 0),
                }))
              }
            />
          </label>
          <label className="server-config-field">
            <span>启动超时（秒）</span>
            <input
              type="number"
              min={30}
              max={1800}
              className="server-config-input"
              value={colabDraft.startup_timeout_seconds}
              onChange={(e) =>
                setColabDraft((p) => ({
                  ...p,
                  startup_timeout_seconds: Math.max(30, Number(e.target.value) || 30),
                }))
              }
            />
          </label>
        </div>

        <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
          <label style={{ display: 'inline-flex', alignItems: 'center', gap: 7, fontSize: 12 }}>
            <input
              type="checkbox"
              checked={colabDraft.high_mem}
              onChange={(e) =>
                setColabDraft((p) => ({ ...p, high_mem: e.target.checked }))
              }
            />
            <span>请求高内存机型 (--high-mem，需 Pro / Pro+，对 L4/TPU 自动忽略)</span>
          </label>
          <label style={{ display: 'inline-flex', alignItems: 'center', gap: 7, fontSize: 12 }}>
            <input
              type="checkbox"
              checked={colabDraft.auto_stop}
              onChange={(e) =>
                setColabDraft((p) => ({ ...p, auto_stop: e.target.checked }))
              }
            />
            <span>空闲超时后自动执行 colab stop 释放算力</span>
          </label>
        </div>

        <div style={{ display: 'flex', flexDirection: 'column', gap: 6, marginTop: 4 }}>
          <div style={{ fontSize: 11.5, color: 'rgba(255,255,255,0.62)' }}>
            每种 GPU / 加速器 Compute Units 每小时参考开销（点击行快速切换）：
          </div>
          <div
            style={{
              borderRadius: 10,
              border: '1px solid rgba(255,255,255,0.08)',
              background: 'rgba(0,0,0,0.22)',
              overflow: 'hidden',
            }}
          >
            {colabCatalog.map((opt, idx) => {
              const isSelected = colabDraft.accelerator === opt.id;
              const balance = selected.runtime?.usageInfo?.balance;
              const activeRate =
                colabDraft.high_mem && opt.cu_per_hour_high_mem != null
                  ? opt.cu_per_hour_high_mem
                  : opt.cu_per_hour;
              const estHours = formatColabEstHours(balance, activeRate);
              return (
                <button
                  key={opt.id}
                  type="button"
                  onClick={() =>
                    setColabDraft((p) => ({ ...p, accelerator: opt.id }))
                  }
                  style={{
                    width: '100%',
                    display: 'grid',
                    gridTemplateColumns: 'minmax(110px, 1.3fr) 68px minmax(110px, 1fr) auto',
                    alignItems: 'center',
                    gap: 8,
                    padding: '7px 10px',
                    fontSize: 12,
                    textAlign: 'left',
                    background: isSelected
                      ? 'rgba(168,199,250,0.14)'
                      : 'transparent',
                    color: isSelected ? '#e8f0fe' : 'rgba(255,255,255,0.78)',
                    border: 'none',
                    borderTop: idx > 0 ? '1px solid rgba(255,255,255,0.06)' : 'none',
                    cursor: 'pointer',
                  }}
                >
                  <span style={{ fontWeight: isSelected ? 600 : 500 }}>
                    {opt.id}
                    <span style={{ marginLeft: 6, fontSize: 11, color: 'rgba(255,255,255,0.5)' }}>
                      {opt.label.replace(/^NVIDIA\s+/, '')}
                    </span>
                  </span>
                  <span style={{ fontSize: 11.5, color: 'rgba(255,255,255,0.58)' }}>
                    {opt.vram_gb ? `${opt.vram_gb}GB` : '—'}
                  </span>
                  <span style={{ fontVariantNumeric: 'tabular-nums', fontWeight: 500, color: isSelected ? '#a8c7fa' : '#fdd663' }}>
                    {activeRate != null ? `~${activeRate.toFixed(2)} CU/h` : '—'}
                    {opt.cu_per_hour_high_mem != null && !colabDraft.high_mem ? (
                      <span style={{ marginLeft: 4, fontSize: 10.5, color: 'rgba(255,255,255,0.45)', fontWeight: 400 }}>
                        (HM ~{opt.cu_per_hour_high_mem.toFixed(2)})
                      </span>
                    ) : null}
                  </span>
                  <span style={{ fontSize: 11, color: estHours ? '#34d399' : 'rgba(255,255,255,0.45)', textAlign: 'right', whiteSpace: 'nowrap' }}>
                    {estHours ? `可跑 ${estHours}` : opt.tier_hint}
                  </span>
                </button>
              );
            })}
          </div>
          <div style={{ fontSize: 11, color: 'rgba(255,255,255,0.46)' }}>
            参考开销（Google Colab 实际消耗随地区与负载动态浮动，以实时 Usage rate 为准；约 $0.10/CU）
          </div>
        </div>
      </div>

      {(() => {
        const linkedFizgigs = servers.filter(
          (s) =>
            s.kind === 'fizgig' &&
            (s.config as Partial<FizgigServerConfig> | undefined)?.colab_fizgig?.colab_server_id === selected.id
        );
        return (
          <div className="server-section-block" style={{ flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 8 }}>
            <div style={{ fontSize: 12, color: 'rgba(255,255,255,0.68)' }}>
              {linkedFizgigs.length > 0 ? (
                <>
                  已绑定 Fizgig 训练服务：
                  <strong style={{ color: '#e8eaed' }}>
                    {linkedFizgigs.map((f) => f.name).join('、')}
                  </strong>
                </>
              ) : (
                <>Fizgig 训练服务已独立至「Fizgig 训练」标签页，与 Modal / myhost 统一管理。</>
              )}
            </div>
            <button
              type="button"
              className="server-config-btn"
              onClick={() => {
                setActiveTab('fizgig');
                if (linkedFizgigs[0]) {
                  setSelectedByKind((prev) => ({ ...prev, fizgig: linkedFizgigs[0].id }));
                }
              }}
            >
              <MaterialIcon name="arrow_forward" size={14} />
              <span>{linkedFizgigs.length > 0 ? '前往 Fizgig 配置' : '去 Fizgig 训练页添加'}</span>
            </button>
          </div>
        );
      })()}

      <div className="server-section-block">
        <div className="server-kicker">03 · COLAB RUNTIME & CONNECTIVITY LOGS</div>
        <div style={{ fontSize: 12, color: 'rgba(255,255,255,0.72)', display: 'flex', flexDirection: 'column', gap: 6 }}>
          <div>
            CLI：
            <code style={{ color: selected.runtime?.cliResolved ? '#81e6d9' : '#f28b82' }}>
              {selected.runtime?.cliResolved || '未找到'}
            </code>
            {selected.runtime?.cliVersion ? ` · v${selected.runtime.cliVersion}` : ''}
          </div>
          <div>
            认证状态：
            {selected.runtime?.authenticated === true ? (
              <span style={{ color: '#34d399', fontWeight: 500 }}>已认证</span>
            ) : selected.runtime?.authenticated === false ? (
              <span style={{ color: '#f28b82', fontWeight: 500 }}>未登录</span>
            ) : (
              <span style={{ color: 'rgba(255,255,255,0.55)' }}>待检测（点击「检测连通性」）</span>
            )}
          </div>
          {selected.runtime?.authHint && (
            <div className="modal-runtime-detail error" style={{ whiteSpace: 'normal' }}>
              {selected.runtime.authHint}
            </div>
          )}
          <div>
            阶段：{selected.runtime?.phase || '—'}
            {selected.runtime?.detail ? ` · ${selected.runtime.detail}` : ''}
            {selected.runtime?.lastSyncAt ? (
              <span style={{ color: 'rgba(255,255,255,0.45)' }}>
                {' '}
                · 状态自动同步 {new Date(selected.runtime.lastSyncAt).toLocaleTimeString()}
              </span>
            ) : null}
          </div>
          {selected.runtime?.keepalive && (
            <div
              style={{
                display: 'flex',
                alignItems: 'center',
                gap: 6,
                padding: '6px 9px',
                borderRadius: 8,
                background: 'rgba(253,214,99,0.1)',
                border: '1px solid rgba(253,214,99,0.32)',
                color: '#fdd663',
              }}
            >
              <MaterialIcon name="keep" size={14} />
              <span>
                已保留 Colab 资源：空闲自动停止与训练结束自动释放已拦截
                {selected.runtime.keepaliveReason ? ` · ${selected.runtime.keepaliveReason}` : ''}
                ；点击「停止释放」可立即释放
              </span>
            </div>
          )}
          {selected.runtime?.fizgigEnabled && (
            <div>
              Fizgig 隧道：
              <code style={{ color: selected.runtime?.fizgigReady ? '#34d399' : 'rgba(255,255,255,0.65)' }}>
                {selected.runtime?.fizgigUrl || `http://127.0.0.1:${colabDraft.local_port ?? 18082}`}
              </code>
              {selected.runtime?.fizgigReady ? '（已就绪）' : '（未启动）'}
              {selected.runtime?.driveMounted ? ' · Google Drive 已挂载' : ''}
            </div>
          )}
          {selected.runtime?.device && (
            <div>
              实际设备：
              <span
                style={{
                  color:
                    selected.runtime.deviceMatches === false
                      ? '#fdd663'
                      : '#34d399',
                  fontWeight: 500,
                }}
              >
                {selected.runtime.device}
                {selected.runtime.deviceMatches === false
                  ? `（与配置 ${colabDraft.accelerator} 不符，请停止释放后重新申请）`
                  : ''}
              </span>
            </div>
          )}
          {selected.runtime?.resources &&
            Object.keys(selected.runtime.resources).length > 0 && (
              <div className="server-config-grid" style={{ marginTop: 4 }}>
                {selected.runtime.resources.vram_total_mb ? (
                  <div className="forge-micro-badge">
                    VRAM：{formatMbToGb(selected.runtime.resources.vram_used_mb)} / {formatMbToGb(selected.runtime.resources.vram_total_mb)}
                  </div>
                ) : null}
                {selected.runtime.resources.ram_total_mb ? (
                  <div className="forge-micro-badge">
                    RAM：{formatMbToGb(selected.runtime.resources.ram_used_mb)} / {formatMbToGb(selected.runtime.resources.ram_total_mb)}
                  </div>
                ) : null}
                {selected.runtime.resources.disk_total_gb ? (
                  <div className="forge-micro-badge">
                    磁盘：{selected.runtime.resources.disk_used_gb ?? '—'}GB / {selected.runtime.resources.disk_total_gb}GB（余 {selected.runtime.resources.disk_free_gb ?? '—'}GB）
                  </div>
                ) : null}
                {selected.runtime.resources.cuda_version ? (
                  <div className="forge-micro-badge">
                    CUDA：{selected.runtime.resources.cuda_version}
                  </div>
                ) : null}
                {selected.runtime.resources.python_version ? (
                  <div className="forge-micro-badge">
                    Python：{selected.runtime.resources.python_version}
                  </div>
                ) : null}
                {selected.runtime.resources.hostname ? (
                  <div className="forge-micro-badge">
                    Host：{selected.runtime.resources.hostname}
                  </div>
                ) : null}
              </div>
            )}
          {(selected.runtime?.usageInfo &&
            (selected.runtime.usageInfo.balance != null ||
              selected.runtime.usageInfo.rateHourly != null ||
              selected.runtime.usageInfo.activeAssignments != null)) ? (
            <div
              style={{
                display: 'flex',
                alignItems: 'center',
                gap: 10,
                flexWrap: 'wrap',
                padding: '8px 10px',
                borderRadius: 8,
                background: 'rgba(255,255,255,0.04)',
                border: '1px solid rgba(255,255,255,0.08)',
              }}
            >
              {selected.runtime.usageInfo.balance != null && (
                <span>
                  Compute Unit 余额：
                  <strong style={{ color: '#34d399', fontVariantNumeric: 'tabular-nums' }}>
                    {selected.runtime.usageInfo.balance.toFixed(2)} CU
                  </strong>
                </span>
              )}
              {selected.runtime.usageInfo.rateHourly != null && (
                <span>
                  当前消耗速率：
                  <strong
                    style={{
                      color:
                        selected.runtime.usageInfo.rateHourly > 0
                          ? '#fdd663'
                          : 'rgba(255,255,255,0.75)',
                      fontVariantNumeric: 'tabular-nums',
                    }}
                  >
                    {selected.runtime.usageInfo.rateHourly.toFixed(2)} CU/h
                  </strong>
                  {(() => {
                    const rem = formatColabEstHours(
                      selected.runtime.usageInfo?.balance,
                      selected.runtime.usageInfo?.rateHourly
                    );
                    return rem ? `（按当前速率剩余${rem}）` : '';
                  })()}
                </span>
              )}
              {selected.runtime.usageInfo.activeAssignments != null && (
                <span>
                  活跃分配：{selected.runtime.usageInfo.activeAssignments}
                </span>
              )}
            </div>
          ) : selected.runtime?.usage ? (
            <div>Compute Units：{selected.runtime.usage}</div>
          ) : null}
          <div
            style={{
              display: 'flex',
              flexDirection: 'column',
              gap: 6,
              padding: '8px 10px',
              borderRadius: 8,
              background: 'rgba(255,255,255,0.03)',
              border: '1px solid rgba(255,255,255,0.08)',
            }}
          >
            <div
              style={{
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'space-between',
                gap: 8,
              }}
            >
              <span style={{ fontSize: 12, color: 'rgba(255,255,255,0.78)' }}>
                云端会话（colab sessions · {selected.runtime?.activeSessions?.length ?? 0}）
              </span>
              <button
                type="button"
                className="btn-ghost"
                style={{ padding: '2px 8px', fontSize: 11.5 }}
                disabled={Boolean(colabSessionBusy)}
                onClick={async () => {
                  setColabSessionBusy('__refresh__');
                  setColabSessionError('');
                  try {
                    await apiClient.refreshColabSessions(selected.id);
                  } catch (err) {
                    setColabSessionError(err instanceof Error ? err.message : '刷新会话失败');
                  } finally {
                    setColabSessionBusy('');
                  }
                }}
              >
                {colabSessionBusy === '__refresh__' ? '刷新中…' : '刷新会话'}
              </button>
            </div>
            {colabSessionError && (
              <div style={{ fontSize: 11.5, color: '#f87171' }}>{colabSessionError}</div>
            )}
            {selected.runtime?.activeSessions && selected.runtime.activeSessions.length > 0 ? (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 5 }}>
                {selected.runtime.activeSessions.map((row, idx) => {
                  const match = /^\s*(?:\[[^\]]+\]\s*)?([^\s|]+)/.exec(row);
                  const endpoint = match ? match[1].trim() : row.trim();
                  const stoppingThis = colabSessionBusy === endpoint;
                  const orphanSession = row.trim().startsWith('[?]');
                  const adoptKey = `adopt:${endpoint}`;
                  const adoptingThis = colabSessionBusy === adoptKey;
                  const canAdopt =
                    !colabSessionBusy &&
                    selected.status !== 'online' &&
                    selected.status !== 'starting';
                  return (
                    <div
                      key={`${endpoint}-${idx}`}
                      style={{
                        display: 'flex',
                        alignItems: 'center',
                        justifyContent: 'space-between',
                        gap: 8,
                        padding: '5px 8px',
                        borderRadius: 6,
                        background: 'rgba(0,0,0,0.22)',
                        border: orphanSession
                          ? '1px solid rgba(253,214,99,0.18)'
                          : '1px solid rgba(255,255,255,0.06)',
                      }}
                    >
                      <span
                        style={{
                          fontFamily: 'var(--font-mono, monospace)',
                          fontSize: 11.5,
                          color: orphanSession ? '#fdd663' : 'rgba(255,255,255,0.85)',
                          wordBreak: 'break-all',
                          flex: 1,
                          minWidth: 0,
                        }}
                      >
                        {row}
                        {orphanSession && (
                          <span
                            style={{
                              marginLeft: 6,
                              padding: '1px 6px',
                              borderRadius: 999,
                              background: 'rgba(253,214,99,0.12)',
                              color: '#fdd663',
                              fontSize: 10.5,
                              whiteSpace: 'nowrap',
                            }}
                          >
                            网页申请
                          </span>
                        )}
                      </span>
                      <span style={{ display: 'inline-flex', gap: 6, flexShrink: 0 }}>
                        {orphanSession && (
                          <button
                            type="button"
                            className="btn-ghost"
                            style={{
                              padding: '2px 8px',
                              fontSize: 11.5,
                              color: '#a8c7fa',
                            }}
                            title={
                              selected.status === 'online' || selected.status === 'starting'
                                ? '当前 Colab 节点正在运行；请先停止释放后再接管其他网页申请会话'
                                : '把网页申请的会话接入本地 CLI 会话并启动使用'
                            }
                            disabled={!canAdopt}
                            onClick={async () => {
                              setColabSessionBusy(adoptKey);
                              setColabSessionError('');
                              try {
                                await apiClient.adoptColabSession(selected.id, endpoint);
                              } catch (err) {
                                setColabSessionError(
                                  err instanceof Error ? err.message : '接管会话失败'
                                );
                              } finally {
                                setColabSessionBusy('');
                              }
                            }}
                          >
                            {adoptingThis ? '接管中…' : '接管'}
                          </button>
                        )}
                        <button
                          type="button"
                          className="btn-ghost"
                          style={{
                            padding: '2px 8px',
                            fontSize: 11.5,
                            color: '#f87171',
                            flexShrink: 0,
                          }}
                          disabled={Boolean(colabSessionBusy)}
                          onClick={async () => {
                            setColabSessionBusy(endpoint);
                            setColabSessionError('');
                            try {
                              await apiClient.stopColabSession(selected.id, endpoint);
                            } catch (err) {
                              setColabSessionError(
                                err instanceof Error ? err.message : '终止会话失败'
                              );
                            } finally {
                              setColabSessionBusy('');
                            }
                          }}
                        >
                          {stoppingThis ? '终止中…' : '终止'}
                        </button>
                      </span>
                    </div>
                  );
                })}
              </div>
            ) : (
              <div style={{ fontSize: 11.5, color: 'rgba(255,255,255,0.48)' }}>
                当前未检测到活跃云端会话（如 CU 速率异常可点右上角「刷新会话」核对）
              </div>
            )}
          </div>
          {!selected.runtime?.configured && selected.runtime?.configError && (
            <div className="modal-runtime-detail error" style={{ whiteSpace: 'normal' }}>
              {selected.runtime.configError}
            </div>
          )}
          {selected.runtime?.error && (
            <div className="modal-runtime-detail error" style={{ whiteSpace: 'normal' }}>
              {selected.runtime.error}
            </div>
          )}
        </div>
        {selected.runtime?.logs && selected.runtime.logs.length > 0 && (
          <pre className="modal-runtime-logs">
            {selected.runtime.logs.join('\n')}
          </pre>
        )}
      </div>
    </div>
  );
};
