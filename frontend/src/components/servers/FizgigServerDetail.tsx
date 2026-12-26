import type React from 'react';
import type { FizgigServerConfig, ServerInstance } from '../../types/flow';
import { FilterSelect } from '../FilterSelect';

interface FizgigServerDetailProps {
  selected: ServerInstance;
  servers: ServerInstance[];
  draftName: string;
  setDraftName: React.Dispatch<React.SetStateAction<string>>;
  draftUrl: string;
  setDraftUrl: React.Dispatch<React.SetStateAction<string>>;
  draftGpu: string;
  setDraftGpu: React.Dispatch<React.SetStateAction<string>>;
  draftToken: string;
  setDraftToken: React.Dispatch<React.SetStateAction<string>>;
  draftClearToken: boolean;
  setDraftClearToken: React.Dispatch<React.SetStateAction<boolean>>;
  draftPassword: string;
  setDraftPassword: React.Dispatch<React.SetStateAction<string>>;
  draftClearPassword: boolean;
  setDraftClearPassword: React.Dispatch<React.SetStateAction<boolean>>;
  fizgigDraft: FizgigServerConfig;
  setFizgigDraft: React.Dispatch<React.SetStateAction<FizgigServerConfig>>;
}

export const FizgigServerDetail: React.FC<FizgigServerDetailProps> = ({
  selected,
  servers,
  draftName,
  setDraftName,
  draftUrl,
  setDraftUrl,
  draftGpu,
  setDraftGpu,
  draftToken,
  setDraftToken,
  draftClearToken,
  setDraftClearToken,
  draftPassword,
  setDraftPassword,
  draftClearPassword,
  setDraftClearPassword,
  fizgigDraft,
  setFizgigDraft,
}) => {
  return (
    <div className="server-form-sections">
      <div className="server-section-block">
        <div className="server-kicker">01 · 连接与鉴权</div>
        <div className="server-config-grid">
          <label className="server-config-field">
            <span>名称</span>
            <input
              className="server-config-input"
              value={draftName}
              onChange={(e) => setDraftName(e.target.value)}
            />
          </label>
          <label className="server-config-field">
            <span>Fizgig Web URL</span>
            <input
              className="server-config-input"
              value={draftUrl}
              onChange={(e) => setDraftUrl(e.target.value)}
              placeholder="http://127.0.0.1:18081"
            />
          </label>
          <div className="server-config-field">
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
              <span>代理令牌 (proxy_token)</span>
              {selected.tokenSet && (
                <button
                  type="button"
                  className="caption-inline-chip"
                  onClick={() => {
                    setDraftClearToken((v) => !v);
                    setDraftToken('');
                  }}
                >
                  {draftClearToken ? '保留原令牌' : '清除已存令牌'}
                </button>
              )}
            </div>
            <input
              type="password"
              className="server-config-input"
              disabled={draftClearToken}
              value={draftToken}
              onChange={(e) => setDraftToken(e.target.value)}
              placeholder={selected.tokenSet ? '已保存；留空保持不变' : 'wk-…ws-…'}
            />
          </div>
          <div className="server-config-field">
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
              <span>Basic Auth 密码</span>
              {selected.passwordSet && (
                <button
                  type="button"
                  className="caption-inline-chip"
                  onClick={() => {
                    setDraftClearPassword((v) => !v);
                    setDraftPassword('');
                  }}
                >
                  {draftClearPassword ? '保留原密码' : '清除密码'}
                </button>
              )}
            </div>
            <input
              type="password"
              className="server-config-input"
              disabled={draftClearPassword}
              value={draftPassword}
              onChange={(e) => setDraftPassword(e.target.value)}
              placeholder={selected.passwordSet ? '已保存；留空保持不变' : '可选'}
            />
          </div>
        </div>
      </div>

      <div className="server-section-block">
        <div className="server-kicker">02 · 部署后端与启动配置</div>
        <div className="segmented-group" style={{ gridTemplateColumns: '1fr 1fr', marginBottom: 4 }}>
          <button
            type="button"
            className={`segmented-btn ${fizgigDraft.launcher_mode !== 'colab' ? 'active' : ''}`}
            onClick={() =>
              setFizgigDraft((p) => ({ ...p, launcher_mode: 'ssh' }))
            }
          >
            本机 / SSH / Modal
          </button>
          <button
            type="button"
            className={`segmented-btn ${fizgigDraft.launcher_mode === 'colab' ? 'active' : ''}`}
            onClick={() =>
              setFizgigDraft((p) => ({
                ...p,
                launcher_mode: 'colab',
                colab_fizgig: {
                  ...(p.colab_fizgig || {
                    colab_server_id: '',
                    local_port: 18082,
                    remote_port: 8081,
                    drive_mount: false,
                    drive_cache_dir: '/content/drive/MyDrive/fizgig_cache',
                    model_families: 'moss_image',
                    prefetch_models: false,
                    ssh_identity: '',
                    auto_stop_after_train: true,
                    modal_project_dir: '',
                  }),
                  colab_server_id:
                    p.colab_fizgig?.colab_server_id ||
                    servers.find((s) => s.kind === 'colab')?.id ||
                    '',
                },
              }))
            }
          >
            Google Colab（Drive + HF）
          </button>
        </div>

        {fizgigDraft.launcher_mode === 'colab' ? (
          (() => {
            const cf = fizgigDraft.colab_fizgig!;
            const colabServers = servers.filter((s) => s.kind === 'colab');
            const updateCf = (patch: Partial<typeof cf>) =>
              setFizgigDraft((p) => ({
                ...p,
                launcher_mode: 'colab',
                colab_fizgig: { ...(p.colab_fizgig || cf), ...patch },
              }));
            return (
              <>
                <div className="server-config-grid">
                  <label className="server-config-field" style={{ gridColumn: '1 / -1' }}>
                    <span>绑定的 Colab 算力实例</span>
                    <FilterSelect
                      className="form-field"
                      ariaLabel="绑定 Colab 算力实例"
                      value={cf.colab_server_id}
                      onChange={(val) => updateCf({ colab_server_id: val })}
                      options={
                        colabServers.length === 0
                          ? [{ value: '', label: '（尚未添加 Colab 算力实例，请先到「Colab 算力」创建）' }]
                          : colabServers.map((cs) => ({
                              value: cs.id,
                              label: `${cs.name}（${cs.gpu || 'GPU'} · ${cs.status === 'online' ? '在线' : '离线'}）`,
                            }))
                      }
                    />
                  </label>
                  <label className="server-config-field">
                    <span>本地隧道端口 (local_port)</span>
                    <input
                      type="number"
                      min={1024}
                      max={65535}
                      className="server-config-input"
                      value={cf.local_port}
                      onChange={(e) => {
                        const port = Math.max(1024, Number(e.target.value) || 18082);
                        updateCf({ local_port: port });
                        setDraftUrl(`http://127.0.0.1:${port}`);
                      }}
                    />
                  </label>
                  <label className="server-config-field">
                    <span>Colab 远端端口 (remote_port)</span>
                    <input
                      type="number"
                      min={1024}
                      max={65535}
                      className="server-config-input"
                      value={cf.remote_port}
                      onChange={(e) =>
                        updateCf({
                          remote_port: Math.max(1024, Number(e.target.value) || 8081),
                        })
                      }
                    />
                  </label>
                  <label className="server-config-field" style={{ gridColumn: '1 / -1' }}>
                    <span>Google Drive 模型缓存目录</span>
                    <input
                      className="server-config-input"
                      value={cf.drive_cache_dir}
                      onChange={(e) => updateCf({ drive_cache_dir: e.target.value })}
                      placeholder="/content/drive/MyDrive/fizgig_cache"
                    />
                  </label>
                  <label className="server-config-field">
                    <span>预拉取模型族 (逗号分隔)</span>
                    <input
                      className="server-config-input"
                      value={cf.model_families}
                      onChange={(e) => updateCf({ model_families: e.target.value })}
                      placeholder="moss_image"
                    />
                  </label>
                  <label className="server-config-field">
                    <span>SSH 私钥路径（可选）</span>
                    <input
                      className="server-config-input"
                      value={cf.ssh_identity}
                      onChange={(e) => updateCf({ ssh_identity: e.target.value })}
                      placeholder="留空自动使用 ~/.ssh/id_ed25519"
                    />
                  </label>
                  <label className="server-config-field" style={{ gridColumn: '1 / -1' }}>
                    <span>modal-fizgig 目录（可选：已合入上游，通常留空）</span>
                    <input
                      className="server-config-input"
                      value={cf.modal_project_dir}
                      onChange={(e) => updateCf({ modal_project_dir: e.target.value })}
                      placeholder="留空直接拉取上游 SurpassHR/Fizgig-MOSS-Image-Edit"
                    />
                  </label>
                </div>
                <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                  <label style={{ display: 'inline-flex', alignItems: 'center', gap: 7, fontSize: 12 }}>
                    <input
                      type="checkbox"
                      checked={cf.drive_mount}
                      onChange={(e) => updateCf({ drive_mount: e.target.checked })}
                    />
                    <span>启动时挂载 Google Drive 持久化模型缓存（未挂载时回退本地 SSD）</span>
                  </label>
                  <label style={{ display: 'inline-flex', alignItems: 'center', gap: 7, fontSize: 12 }}>
                    <input
                      type="checkbox"
                      checked={cf.prefetch_models}
                      onChange={(e) => updateCf({ prefetch_models: e.target.checked })}
                    />
                    <span>启动时自动预拉取指定模型族到缓存目录</span>
                  </label>
                  <label style={{ display: 'inline-flex', alignItems: 'center', gap: 7, fontSize: 12 }}>
                    <input
                      type="checkbox"
                      checked={cf.auto_stop_after_train}
                      onChange={(e) => updateCf({ auto_stop_after_train: e.target.checked })}
                    />
                    <span>训练完成并归档 Hugging Face 后自动停止 Colab 释放算力</span>
                  </label>
                </div>
                {selected.runtime && (
                  <div style={{ fontSize: 11.5, color: 'rgba(255,255,255,0.68)', display: 'flex', gap: 10, flexWrap: 'wrap', paddingTop: 4 }}>
                    <span>算力实例：{selected.runtime.colabServerName || cf.colab_server_id || '未绑定'}</span>
                    <span>隧道：{selected.runtime.tunnelActive ? '已建立' : '未启动'}</span>
                    <span>Fizgig：{selected.runtime.fizgigReady ? '就绪' : '未就绪'}</span>
                    <span>Drive：{selected.runtime.driveMounted ? '已挂载' : '本地回退'}</span>
                    {selected.runtime.keepalive && (
                      <span style={{ color: '#fdd663' }}>保留资源（自动释放已拦截）</span>
                    )}
                  </div>
                )}
              </>
            );
          })()
        ) : (
          <>
            <div className="server-config-grid">
              <label className="server-config-field">
                <span>SSH host（留空=本机）</span>
                <input
                  className="server-config-input"
                  value={fizgigDraft.launcher.host}
                  onChange={(e) =>
                    setFizgigDraft((p) => ({
                      ...p,
                      launcher: { ...p.launcher, host: e.target.value },
                    }))
                  }
                  placeholder="留空=本机"
                />
              </label>
              <label className="server-config-field">
                <span>工作目录</span>
                <input
                  className="server-config-input"
                  value={fizgigDraft.launcher.workdir}
                  onChange={(e) =>
                    setFizgigDraft((p) => ({
                      ...p,
                      launcher: { ...p.launcher, workdir: e.target.value },
                    }))
                  }
                  placeholder="/opt/fizgig"
                />
              </label>
              <label className="server-config-field">
                <span>健康检查 URL</span>
                <input
                  className="server-config-input"
                  value={fizgigDraft.launcher.health_url}
                  onChange={(e) =>
                    setFizgigDraft((p) => ({
                      ...p,
                      launcher: { ...p.launcher, health_url: e.target.value },
                    }))
                  }
                  placeholder="留空时用上面的 Web URL"
                />
              </label>
              <label className="server-config-field">
                <span>GPU 规格说明</span>
                <input
                  className="server-config-input"
                  value={draftGpu}
                  onChange={(e) => setDraftGpu(e.target.value)}
                  placeholder="NVIDIA RTX 4090 (24GB)"
                />
              </label>
            </div>
            <label className="server-config-field">
              <span>启动命令</span>
              <textarea
                className="server-config-textarea"
                rows={2}
                value={fizgigDraft.launcher.start_command}
                onChange={(e) =>
                  setFizgigDraft((p) => ({
                    ...p,
                    launcher: { ...p.launcher, start_command: e.target.value },
                  }))
                }
                placeholder="bash /opt/aigate/20_start_fizgig.sh"
              />
            </label>
            <label className="server-config-field">
              <span>停止命令</span>
              <textarea
                className="server-config-textarea"
                rows={2}
                value={fizgigDraft.launcher.stop_command}
                onChange={(e) =>
                  setFizgigDraft((p) => ({
                    ...p,
                    launcher: { ...p.launcher, stop_command: e.target.value },
                  }))
                }
                placeholder="pkill -f 'bootstrap.py serve'"
              />
            </label>
            <div className="server-config-grid">
              <label className="server-config-field">
                <span>启动超时（秒）</span>
                <input
                  type="number"
                  min={30}
                  max={7200}
                  className="server-config-input"
                  value={fizgigDraft.launcher.startup_timeout_seconds}
                  onChange={(e) =>
                    setFizgigDraft((p) => ({
                      ...p,
                      launcher: {
                        ...p.launcher,
                        startup_timeout_seconds: Math.max(30, Number(e.target.value) || 30),
                      },
                    }))
                  }
                />
              </label>
              <label className="server-config-field">
                <span>停止超时（秒）</span>
                <input
                  type="number"
                  min={5}
                  max={600}
                  className="server-config-input"
                  value={fizgigDraft.launcher.stop_timeout_seconds}
                  onChange={(e) =>
                    setFizgigDraft((p) => ({
                      ...p,
                      launcher: {
                        ...p.launcher,
                        stop_timeout_seconds: Math.max(5, Number(e.target.value) || 5),
                      },
                    }))
                  }
                />
              </label>
            </div>
          </>
        )}
      </div>
    </div>
  );
};
