import type React from 'react';
import type { ModalGpuOption, ModalServerConfig, ServerInstance } from '../../types/flow';
import { FilterSelect } from '../FilterSelect';
import { gpuOptionLabel } from './serverConfigDefaults';

interface ModalServerDetailProps {
  selected: ServerInstance;
  draftName: string;
  setDraftName: React.Dispatch<React.SetStateAction<string>>;
  draftUrl: string;
  setDraftUrl: React.Dispatch<React.SetStateAction<string>>;
  draftToken: string;
  setDraftToken: React.Dispatch<React.SetStateAction<string>>;
  draftClearToken: boolean;
  setDraftClearToken: React.Dispatch<React.SetStateAction<boolean>>;
  modalDraft: ModalServerConfig;
  setModalDraft: React.Dispatch<React.SetStateAction<ModalServerConfig>>;
  gpuCatalog: ModalGpuOption[];
}

export const ModalServerDetail: React.FC<ModalServerDetailProps> = ({
  selected,
  draftName,
  setDraftName,
  draftUrl,
  setDraftUrl,
  draftToken,
  setDraftToken,
  draftClearToken,
  setDraftClearToken,
  modalDraft,
  setModalDraft,
  gpuCatalog,
}) => {
  return (
    <div className="server-form-sections">
      <div className="server-section-block">
        <div className="server-kicker">01 · MODAL PROJECT & CLI</div>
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
            <span>Web URL / Endpoint</span>
            <input
              className="server-config-input"
              value={draftUrl}
              onChange={(e) => setDraftUrl(e.target.value)}
              placeholder="https://modal.run/xmsthc/fizgig"
            />
          </label>
          <label className="server-config-field" style={{ gridColumn: '1 / -1' }}>
            <span>modal-fizgig 目录 (project_dir)</span>
            <input
              className="server-config-input"
              value={modalDraft.project_dir}
              onChange={(e) =>
                setModalDraft((p) => ({ ...p, project_dir: e.target.value }))
              }
              placeholder="~/Projects/…/modal-fizgig"
            />
          </label>
          <label className="server-config-field">
            <span>app.py 文件名</span>
            <input
              className="server-config-input"
              value={modalDraft.app_file}
              onChange={(e) =>
                setModalDraft((p) => ({ ...p, app_file: e.target.value }))
              }
            />
          </label>
          <label className="server-config-field">
            <span>App 名 (app_name)</span>
            <input
              className="server-config-input"
              value={modalDraft.app_name}
              onChange={(e) =>
                setModalDraft((p) => ({ ...p, app_name: e.target.value }))
              }
            />
          </label>
          <label className="server-config-field">
            <span>Modal CLI 路径</span>
            <input
              className="server-config-input"
              value={modalDraft.cli_path}
              onChange={(e) =>
                setModalDraft((p) => ({ ...p, cli_path: e.target.value }))
              }
              placeholder="自动查找"
            />
          </label>
          <label className="server-config-field">
            <span>Modal profile</span>
            <input
              className="server-config-input"
              value={modalDraft.profile}
              onChange={(e) =>
                setModalDraft((p) => ({ ...p, profile: e.target.value }))
              }
              placeholder="当前 profile"
            />
          </label>
          <label className="server-config-field">
            <span>environment</span>
            <input
              className="server-config-input"
              value={modalDraft.environment}
              onChange={(e) =>
                setModalDraft((p) => ({ ...p, environment: e.target.value }))
              }
              placeholder="default"
            />
          </label>
          <div className="server-config-field">
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
              <span>鉴权 Token</span>
              {selected.tokenSet && (
                <button
                  type="button"
                  className="caption-inline-chip"
                  onClick={() => {
                    setDraftClearToken((v) => !v);
                    setDraftToken('');
                  }}
                >
                  {draftClearToken ? '保留原密钥' : '清除已存密钥'}
                </button>
              )}
            </div>
            <input
              type="password"
              className="server-config-input"
              disabled={draftClearToken}
              value={draftToken}
              onChange={(e) => setDraftToken(e.target.value)}
              placeholder={selected.tokenSet ? '已配置；留空保持不变' : '可选'}
            />
          </div>
        </div>
      </div>

      <div className="server-section-block">
        <div className="server-kicker">02 · CLOUD GPU 与自动释放</div>
        <div className="server-config-grid">
          <label className="server-config-field">
            <span>主选 GPU 规格 (L4 起)</span>
            <FilterSelect
              className="form-field"
              ariaLabel="配置 Modal 主选 GPU"
              value={modalDraft.gpu}
              onChange={(val) =>
                setModalDraft((p) => ({ ...p, gpu: val }))
              }
              options={gpuCatalog.map((opt) => ({
                value: opt.id,
                label: gpuOptionLabel(opt),
              }))}
            />
          </label>
          <label className="server-config-field">
            <span>保活容器 (min_containers)</span>
            <FilterSelect
              className="form-field"
              ariaLabel="配置 Modal 保活容器"
              value={String(modalDraft.min_containers)}
              onChange={(val) =>
                setModalDraft((p) => ({
                  ...p,
                  min_containers: Number(val),
                }))
              }
              options={[
                { value: '1', label: '1 · 保持一个 GPU 容器' },
                { value: '0', label: '0 · 仅按请求启动' },
              ]}
            />
          </label>
        </div>

        <label style={{ display: 'inline-flex', alignItems: 'center', gap: 7, fontSize: 12.5 }}>
          <input
            type="checkbox"
            checked={modalDraft.auto_gpu}
            onChange={(e) =>
              setModalDraft((p) => ({ ...p, auto_gpu: e.target.checked }))
            }
          />
          <span>自动选择 GPU（按预估显存从允许列表挑选最便宜的卡）</span>
        </label>

        {modalDraft.auto_gpu && (
          <div className="server-gpu-checklist">
            {gpuCatalog.map((opt) => {
              const checked = modalDraft.allowed_gpus.includes(opt.id);
              return (
                <label key={opt.id} className="server-gpu-check">
                  <input
                    type="checkbox"
                    checked={checked}
                    onChange={(e) =>
                      setModalDraft((p) => ({
                        ...p,
                        allowed_gpus: e.target.checked
                          ? [...p.allowed_gpus, opt.id]
                          : p.allowed_gpus.filter((g) => g !== opt.id),
                      }))
                    }
                  />
                  <span>
                    {opt.id} · {opt.vram_gb}GB · ${opt.usd_per_hour.toFixed(2)}/h
                  </span>
                </label>
              );
            })}
          </div>
        )}

        <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
          <label style={{ display: 'inline-flex', alignItems: 'center', gap: 7, fontSize: 12 }}>
            <input
              type="checkbox"
              checked={modalDraft.auto_stop}
              onChange={(e) =>
                setModalDraft((p) => ({ ...p, auto_stop: e.target.checked }))
              }
            />
            <span>训练完成后自动执行 modal app stop 释放 GPU</span>
          </label>
          <label style={{ display: 'inline-flex', alignItems: 'center', gap: 7, fontSize: 12 }}>
            <input
              type="checkbox"
              checked={modalDraft.auto_proxy_token}
              onChange={(e) =>
                setModalDraft((p) => ({ ...p, auto_proxy_token: e.target.checked }))
              }
            />
            <span>启动时自动注入代理令牌 (auto_proxy_token)</span>
          </label>
          <label style={{ display: 'inline-flex', alignItems: 'center', gap: 7, fontSize: 12 }}>
            <input
              type="checkbox"
              checked={modalDraft.prefetch_models}
              onChange={(e) =>
                setModalDraft((p) => ({ ...p, prefetch_models: e.target.checked }))
              }
            />
            <span>部署后预拉取基座模型权重 (prefetch_models)</span>
          </label>
        </div>

        <div className="server-config-grid">
          <label className="server-config-field">
            <span>排空后等待（秒）</span>
            <input
              type="number"
              min={0}
              max={3600}
              className="server-config-input"
              value={modalDraft.stop_grace_seconds}
              onChange={(e) =>
                setModalDraft((p) => ({
                  ...p,
                  stop_grace_seconds: Math.max(0, Number(e.target.value) || 0),
                }))
              }
            />
          </label>
          <label className="server-config-field">
            <span>启动超时（秒）</span>
            <input
              type="number"
              min={60}
              max={7200}
              className="server-config-input"
              value={modalDraft.startup_timeout_seconds}
              onChange={(e) =>
                setModalDraft((p) => ({
                  ...p,
                  startup_timeout_seconds: Math.max(60, Number(e.target.value) || 60),
                }))
              }
            />
          </label>
        </div>
      </div>

      <div className="server-section-block">
        <div className="server-kicker">03 · MODAL RUNTIME & DEPLOY LOGS</div>
        <div style={{ fontSize: 12, color: 'rgba(255,255,255,0.72)', display: 'flex', flexDirection: 'column', gap: 6 }}>
          <div>
            CLI：
            <code style={{ color: selected.runtime?.cliResolved ? '#81e6d9' : '#f28b82' }}>
              {selected.runtime?.cliResolved || '未找到'}
            </code>
          </div>
          <div>
            阶段：{selected.runtime?.phase || '—'}
            {selected.runtime?.detail ? ` · ${selected.runtime.detail}` : ''}
          </div>
          {(selected.runtime?.appState || typeof selected.runtime?.activeContainers === 'number') && (
            <div>
              控制面状态：{selected.runtime?.appState || '—'}
              {typeof selected.runtime?.activeContainers === 'number'
                ? ` · 活跃容器 ${selected.runtime.activeContainers}`
                : ''}
              {selected.runtime?.skippedHttpProbe ? '（已跳过 HTTP 探测，未唤醒 GPU）' : ''}
            </div>
          )}
          {selected.runtime?.device && (
            <div>
              实际 GPU：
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
                  ? `（与配置 ${modalDraft.gpu} 不符，请停止释放后重新启动）`
                  : ''}
              </span>
            </div>
          )}
          {!selected.runtime?.configured && selected.runtime?.configError && (
            <div className="modal-runtime-detail error">
              {selected.runtime.configError}
            </div>
          )}
          {selected.runtime?.error && (
            <div className="modal-runtime-detail error">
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
