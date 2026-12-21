import type React from 'react';
import type { ComfyServerConfig, ServerInstance } from '../../types/flow';
import { FilterSelect } from '../FilterSelect';

interface ComfyuiServerDetailProps {
  selected: ServerInstance;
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
  comfyDraft: ComfyServerConfig;
  setComfyDraft: React.Dispatch<React.SetStateAction<ComfyServerConfig>>;
}

export const ComfyuiServerDetail: React.FC<ComfyuiServerDetailProps> = ({
  selected,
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
  comfyDraft,
  setComfyDraft,
}) => {
  return (
    <div className="server-form-sections">
      <div className="server-section-block">
        <div className="server-kicker">COMFYUI · SEEDVR2 放大实例</div>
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
            <span>ComfyUI URL</span>
            <input
              className="server-config-input"
              value={draftUrl}
              onChange={(e) => setDraftUrl(e.target.value)}
              placeholder="http://127.0.0.1:8188"
            />
          </label>
          <label className="server-config-field">
            <span>GPU 规格说明</span>
            <input
              className="server-config-input"
              value={draftGpu}
              onChange={(e) => setDraftGpu(e.target.value)}
              placeholder="T4 (1280px 短边上限)"
            />
          </label>
          <div className="server-config-field">
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
              <span>代理令牌</span>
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
              placeholder={selected.tokenSet ? '已保存；留空保持不变' : '可选'}
            />
          </div>
          <label className="server-config-field">
            <span>短边上限 (max_short_edge)</span>
            <input
              type="number"
              min={512}
              max={4096}
              step={64}
              className="server-config-input"
              value={comfyDraft.max_short_edge}
              onChange={(e) =>
                setComfyDraft((p) => ({
                  ...p,
                  max_short_edge: Math.max(512, Number(e.target.value) || 1280),
                }))
              }
            />
          </label>
          <label className="server-config-field">
            <span>色彩校正 (color_correction)</span>
            <FilterSelect
              className="form-field"
              ariaLabel="配置 ComfyUI 色彩校正"
              value={comfyDraft.color_correction}
              onChange={(val) =>
                setComfyDraft((p) => ({ ...p, color_correction: val }))
              }
              options={[
                { value: 'lab', label: 'lab（保色最稳）' },
                { value: 'wavelet', label: 'wavelet' },
                { value: 'adain', label: 'adain' },
                { value: 'none', label: 'none（不校正）' },
              ]}
            />
          </label>
          <label className="server-config-field">
            <span>长边上限 (max_resolution)</span>
            <input
              type="number"
              min={512}
              max={4096}
              step={64}
              className="server-config-input"
              value={comfyDraft.max_resolution ?? 2048}
              onChange={(e) =>
                setComfyDraft((p) => ({
                  ...p,
                  max_resolution: Math.max(512, Number(e.target.value) || 2048),
                }))
              }
            />
          </label>
          <label className="server-config-field">
            <span>显存卸载策略 (offload_device)</span>
            <FilterSelect
              className="form-field"
              ariaLabel="配置 ComfyUI 显存卸载策略"
              value={comfyDraft.offload_device || 'cuda:0'}
              onChange={(val) => {
                setComfyDraft((p) => ({
                  ...p,
                  offload_device: val,
                  cache_model: val === 'none' ? false : p.cache_model ?? true,
                }));
              }}
              options={[
                { value: 'cuda:0', label: 'cuda:0（常驻显存并缓存模型，最快，推荐 16GB+）' },
                { value: 'cpu', label: 'cpu（卸载到内存并缓存，省显存但较慢）' },
                { value: 'none', label: 'none（不卸载也不缓存，每次重载模型）' },
              ]}
            />
          </label>
          <div style={{ gridColumn: '1 / -1', display: 'flex', flexDirection: 'column', gap: 6, paddingTop: 2 }}>
            <label style={{ display: 'inline-flex', alignItems: 'center', gap: 7, fontSize: 12 }}>
              <input
                type="checkbox"
                disabled={(comfyDraft.offload_device || 'cuda:0') === 'none'}
                checked={
                  (comfyDraft.offload_device || 'cuda:0') === 'none'
                    ? false
                    : (comfyDraft.cache_model ?? true)
                }
                onChange={(e) =>
                  setComfyDraft((p) => ({ ...p, cache_model: e.target.checked }))
                }
              />
              <span>
                常驻缓存 DiT/VAE 模型 (cache_model
                {(comfyDraft.offload_device || 'cuda:0') === 'none'
                  ? ' · offload_device=none 时 ComfyUI 不支持缓存'
                  : '，批量放大免重复加载'}
                )
              </span>
            </label>
            <label style={{ display: 'inline-flex', alignItems: 'center', gap: 7, fontSize: 12 }}>
              <input
                type="checkbox"
                checked={comfyDraft.encode_tiled ?? false}
                onChange={(e) =>
                  setComfyDraft((p) => ({ ...p, encode_tiled: e.target.checked }))
                }
              />
              <span>VAE 编码分块 (encode_tiled，低显存爆显存时再启用)</span>
            </label>
            <label style={{ display: 'inline-flex', alignItems: 'center', gap: 7, fontSize: 12 }}>
              <input
                type="checkbox"
                checked={comfyDraft.decode_tiled ?? true}
                onChange={(e) =>
                  setComfyDraft((p) => ({ ...p, decode_tiled: e.target.checked }))
                }
              />
              <span>VAE 解码分块 (decode_tiled，防止 2048px 解码 OOM)</span>
            </label>
          </div>
          <label className="server-config-field" style={{ gridColumn: '1 / -1' }}>
            <span>自定义工作流 JSON 路径（留空使用内置 SeedVR2 图）</span>
            <input
              className="server-config-input"
              value={comfyDraft.workflow}
              onChange={(e) =>
                setComfyDraft((p) => ({ ...p, workflow: e.target.value }))
              }
              placeholder="/path/to/seedvr2_workflow.json"
            />
          </label>
        </div>
      </div>
    </div>
  );
};
