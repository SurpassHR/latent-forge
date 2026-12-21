import React from 'react';
import type { HfBackupConfig, ServerInstance } from '../../types/flow';
import { FilterSelect } from '../FilterSelect';
import { MaterialIcon } from '../MaterialIcon';
import { formatFullTimestamp, formatTimestamp } from './trainingFormatters';

export interface HfBackupDraft {
  enabled: boolean;
  repo: string;
  path: string;
  private: boolean;
  modal_secret_name: string;
  include: { loras: boolean; samples: boolean; states: boolean; dataset: boolean };
  delete_after_upload: boolean;
}

interface TrainingHfConfigPanelProps {
  hfConfig: HfBackupConfig | null;
  hfDraft: HfBackupDraft | null;
  setHfDraft: React.Dispatch<React.SetStateAction<HfBackupDraft | null>>;
  hfTokenInput: string;
  setHfTokenInput: React.Dispatch<React.SetStateAction<string>>;
  syncHostServerId: string;
  setSyncHostServerId: React.Dispatch<React.SetStateAction<string>>;
  selfHostedFizgigServers: ServerInstance[];
  hfTokenSyncing: boolean;
  hfSaving: boolean;
  onSave: () => void | Promise<void>;
  onClearToken: () => void | Promise<void>;
  onSyncToken: () => void | Promise<void>;
}

export const TrainingHfConfigPanel: React.FC<TrainingHfConfigPanelProps> = ({
  hfConfig,
  hfDraft,
  setHfDraft,
  hfTokenInput,
  setHfTokenInput,
  syncHostServerId,
  setSyncHostServerId,
  selfHostedFizgigServers,
  hfTokenSyncing,
  hfSaving,
  onSave,
  onClearToken,
  onSyncToken,
}) => (
        <div className="train-hf-config-panel">
          <div
            style={{
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
              gap: 10,
              flexWrap: 'wrap',
              marginBottom: 10,
            }}
          >
            <div>
              <div style={{ fontSize: 13.5, fontWeight: 600 }}>
                Hugging Face 自动归档配置（训练端直传）
              </div>
              <div style={{ fontSize: 11.5, color: 'rgba(255,255,255,0.56)', marginTop: 2 }}>
                由 Modal CPU 容器（不占 GPU、离线可传）或训练机 Fizgig 进程直接上传，权重不经 Studio 中转
                {hfConfig?.tokenSync?.syncedAt && (
                  <span
                    style={{
                      marginLeft: 8,
                      color: hfConfig.tokenSync.ok ? '#34d399' : '#f28b82',
                    }}
                  >
                    · 上次同步 Token：{hfConfig.tokenSync.serverName || hfConfig.tokenSync.host} ·{' '}
                    {formatTimestamp(hfConfig.tokenSync.syncedAt)}
                    {hfConfig.tokenSync.ok ? '（成功）' : '（失败）'}
                  </span>
                )}
              </div>
            </div>
            <div style={{ display: 'inline-flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
              {selfHostedFizgigServers.length > 1 && (
                <FilterSelect
                  className="hf-token-sync"
                  ariaLabel="选择要同步 HF Token 的自建训练机"
                  value={syncHostServerId || selfHostedFizgigServers[0]?.id || ''}
                  onChange={(val) => setSyncHostServerId(val)}
                  options={selfHostedFizgigServers.map((s) => ({
                    value: s.id,
                    label: `${s.name} (${s.status === 'online' ? '在线' : '离线'})`,
                  }))}
                />
              )}
              {selfHostedFizgigServers.length > 0 && (
                <button
                  type="button"
                  className="pairing-btn"
                  style={{ height: 30, fontSize: 12 }}
                  disabled={hfTokenSyncing || hfSaving || (!hfConfig?.tokenSet && !hfTokenInput.trim())}
                  title={
                    hfConfig?.tokenSync?.syncedAt
                      ? `上次同步：${hfConfig.tokenSync.serverName || hfConfig.tokenSync.host} · ${formatFullTimestamp(hfConfig.tokenSync.syncedAt)}${hfConfig.tokenSync.ok ? '（成功）' : `（失败：${hfConfig.tokenSync.error || ''}）`}`
                      : '通过 SSH 管道将 Studio 的 HF Token 同步至自建机 ~/.huggingface/token (0600)'
                  }
                  onClick={() => void onSyncToken()}
                >
                  <MaterialIcon name="sync" size={14} />
                  <span>
                    {hfTokenSyncing
                      ? '同步中…'
                      : `同步 Token 到 ${
                          selfHostedFizgigServers.find(
                            (s) => s.id === (syncHostServerId || selfHostedFizgigServers[0]?.id)
                          )?.name || '自建机'
                        }`}
                  </span>
                </button>
              )}
              <button
                type="button"
                className="editor-primary-pill"
                style={{ height: 30, fontSize: 12 }}
                disabled={hfSaving || !hfDraft}
                onClick={() => void onSave()}
              >
                {hfSaving ? '保存中…' : '保存配置'}
              </button>
            </div>
          </div>

          {!hfDraft ? (
            <div style={{ fontSize: 12, color: 'rgba(255,255,255,0.5)' }}>读取配置中…</div>
          ) : (
            <div className="train-hf-config-grid">
              <label className="train-hf-field">
                <span>HF 仓库模板（如 owner/{'{target}'}）</span>
                <input
                  type="text"
                  value={hfDraft.repo}
                  placeholder="SurpassHR/{target}"
                  onChange={(e) => setHfDraft({ ...hfDraft, repo: e.target.value })}
                />
              </label>
              <label className="train-hf-field">
                <span>子目录模板（如 {'{version}'}）</span>
                <input
                  type="text"
                  value={hfDraft.path}
                  placeholder="{version}"
                  onChange={(e) => setHfDraft({ ...hfDraft, path: e.target.value })}
                />
              </label>
              <label className="train-hf-field">
                <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                  <span>HF Token（Write 权限，只写保存 0600）</span>
                  {hfConfig && (
                    <span
                      className="forge-micro-badge"
                      style={{
                        color: hfConfig.tokenSet || hfConfig.localTokenDetected ? '#34d399' : '#fdd663',
                        borderColor:
                          hfConfig.tokenSet || hfConfig.localTokenDetected
                            ? 'rgba(52,211,153,0.4)'
                            : 'rgba(253,214,99,0.4)',
                      }}
                    >
                      {hfConfig.tokenSource === 'studio'
                        ? '已保存 Studio Token'
                        : hfConfig.tokenSource === 'env'
                          ? '来自环境变量'
                          : hfConfig.tokenSource === 'local'
                            ? '来自 ~/.huggingface/token'
                            : '未检测到 Token'}
                    </span>
                  )}
                  <a
                    className="train-hf-link-pill"
                    href="https://huggingface.co/settings/tokens/new?tokenType=write"
                    target="_blank"
                    rel="noopener noreferrer"
                    style={{ marginLeft: 'auto', height: 20, fontSize: 11, padding: '0 8px' }}
                    title="在 Hugging Face 打开创建 Write Token 页面"
                    onClick={(e) => e.stopPropagation()}
                  >
                    <MaterialIcon name="open_in_new" size={12} />
                    <span>创建 Token</span>
                  </a>
                </span>
                <div style={{ display: 'flex', gap: 6 }}>
                  <input
                    type="password"
                    autoComplete="new-password"
                    style={{ flex: 1, minWidth: 0 }}
                    value={hfTokenInput}
                    placeholder={
                      hfConfig?.tokenSource === 'studio'
                        ? '已保存，留空保持不变'
                        : 'hf_...（用于 Modal CPU 上传）'
                    }
                    onChange={(e) => setHfTokenInput(e.target.value)}
                  />
                  {hfConfig?.tokenSource === 'studio' && (
                    <button
                      type="button"
                      disabled={hfSaving}
                      style={{
                        height: 32,
                        padding: '0 10px',
                        borderRadius: 8,
                        background: 'rgba(242,139,130,0.14)',
                        color: '#f28b82',
                        fontSize: 12,
                        whiteSpace: 'nowrap',
                      }}
                      onClick={() => void onClearToken()}
                    >
                      清除
                    </button>
                  )}
                </div>
              </label>
              <label className="train-hf-field">
                <span>Modal Secret 名（可选，未填 Token 时使用）</span>
                <input
                  type="text"
                  value={hfDraft.modal_secret_name}
                  placeholder="huggingface-secret"
                  onChange={(e) =>
                    setHfDraft({ ...hfDraft, modal_secret_name: e.target.value })
                  }
                />
              </label>
              <div
                style={{
                  gridColumn: '1 / -1',
                  fontSize: 11.5,
                  color: 'rgba(255,255,255,0.52)',
                }}
              >
                若上传报 403 Forbidden，说明当前使用的 Token 没有目标命名空间（如你的 HF 用户名）的创建/写入权限；
                请在 HF 生成具备 <strong>Write</strong>（或 Fine-grained 勾选 Repositories write）的 Token 后填在这里保存。自有 Fizgig 训练机直传使用训练机本机的 HF_TOKEN / ~/.huggingface/token。
                {' '}示例归档结构：<code>{(hfDraft.repo || 'owner/{target}').replace('{target}', 'rmstyle')}/{(hfDraft.path || '{version}').replace('{version}', 'v1').replace('{lora}', 'rmstyle_v1').replace('{dataset}', 'ds')}/{'{loras,samples,states,dataset}/'}</code>
              </div>
              <div className="train-hf-checks">
                <label>
                  <input
                    type="checkbox"
                    checked={hfDraft.enabled}
                    onChange={(e) => setHfDraft({ ...hfDraft, enabled: e.target.checked })}
                  />
                  <span>启用完训自动上传</span>
                </label>
                <label>
                  <input
                    type="checkbox"
                    checked={hfDraft.private}
                    onChange={(e) => setHfDraft({ ...hfDraft, private: e.target.checked })}
                  />
                  <span>私有仓库</span>
                </label>
                <label>
                  <input
                    type="checkbox"
                    checked={hfDraft.include.loras}
                    onChange={(e) =>
                      setHfDraft({
                        ...hfDraft,
                        include: { ...hfDraft.include, loras: e.target.checked },
                      })
                    }
                  />
                  <span>LoRA 权重</span>
                </label>
                <label>
                  <input
                    type="checkbox"
                    checked={hfDraft.include.samples}
                    onChange={(e) =>
                      setHfDraft({
                        ...hfDraft,
                        include: { ...hfDraft.include, samples: e.target.checked },
                      })
                    }
                  />
                  <span>采样图</span>
                </label>
                <label>
                  <input
                    type="checkbox"
                    checked={hfDraft.include.states}
                    onChange={(e) =>
                      setHfDraft({
                        ...hfDraft,
                        include: { ...hfDraft.include, states: e.target.checked },
                      })
                    }
                  />
                  <span>续训 State</span>
                </label>
                <label>
                  <input
                    type="checkbox"
                    checked={hfDraft.include.dataset}
                    onChange={(e) =>
                      setHfDraft({
                        ...hfDraft,
                        include: { ...hfDraft.include, dataset: e.target.checked },
                      })
                    }
                  />
                  <span>训练数据集与 caption</span>
                </label>
              </div>
            </div>
          )}
        </div>
);
