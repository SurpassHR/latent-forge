import type React from 'react';
import type { CaptionServerConfig, ServerInstance } from '../../types/flow';

interface CaptionServerDetailProps {
  selected: ServerInstance;
  draftName: string;
  setDraftName: React.Dispatch<React.SetStateAction<string>>;
  draftUrl: string;
  setDraftUrl: React.Dispatch<React.SetStateAction<string>>;
  draftToken: string;
  setDraftToken: React.Dispatch<React.SetStateAction<string>>;
  draftClearToken: boolean;
  setDraftClearToken: React.Dispatch<React.SetStateAction<boolean>>;
  captionDraft: CaptionServerConfig;
  setCaptionDraft: React.Dispatch<React.SetStateAction<CaptionServerConfig>>;
}

export const CaptionServerDetail: React.FC<CaptionServerDetailProps> = ({
  selected,
  draftName,
  setDraftName,
  draftUrl,
  setDraftUrl,
  draftToken,
  setDraftToken,
  draftClearToken,
  setDraftClearToken,
  captionDraft,
  setCaptionDraft,
}) => {
  return (
    <div className="server-form-sections">
      <div className="server-section-block">
        <div className="server-kicker">打标后端模式</div>
        <div className="server-config-grid">
          <label className="server-config-field">
            <span>实例名称</span>
            <input
              className="server-config-input"
              value={draftName}
              onChange={(e) => setDraftName(e.target.value)}
            />
          </label>
          <div className="server-config-field">
            <span>引擎类型</span>
            <div className="segmented-group" style={{ gridTemplateColumns: '1fr 1fr' }}>
              <button
                type="button"
                className={`segmented-btn ${captionDraft.backend === 'local' ? 'active' : ''}`}
                onClick={() =>
                  setCaptionDraft((p) => ({ ...p, backend: 'local' }))
                }
              >
                内置 JoyCaption
              </button>
              <button
                type="button"
                className={`segmented-btn ${captionDraft.backend === 'openai' ? 'active' : ''}`}
                onClick={() =>
                  setCaptionDraft((p) => ({ ...p, backend: 'openai' }))
                }
              >
                OpenAI 兼容 LLM
              </button>
            </div>
          </div>
        </div>

        {captionDraft.backend === 'local' ? (
          <div className="server-config-grid">
            <label className="server-config-field">
              <span>服务地址 (URL)</span>
              <input
                className="server-config-input"
                value={draftUrl}
                onChange={(e) => setDraftUrl(e.target.value)}
                placeholder="http://127.0.0.1:8088/v1"
              />
            </label>
            <label className="server-config-field">
              <span>监听端口</span>
              <input
                type="number"
                min={1024}
                max={65535}
                className="server-config-input"
                value={captionDraft.local.port}
                onChange={(e) =>
                  setCaptionDraft((p) => ({
                    ...p,
                    local: { ...p.local, port: Number(e.target.value) || 8088 },
                  }))
                }
              />
            </label>
            <label className="server-config-field">
              <span>模型文件名</span>
              <input
                className="server-config-input"
                value={captionDraft.local.model_file}
                onChange={(e) =>
                  setCaptionDraft((p) => ({
                    ...p,
                    local: { ...p.local, model_file: e.target.value },
                  }))
                }
                placeholder="llama-joycaption-beta-one-Q4_K"
              />
            </label>
            <label className="server-config-field">
              <span>mmproj 文件</span>
              <input
                className="server-config-input"
                value={captionDraft.local.mmproj_file}
                onChange={(e) =>
                  setCaptionDraft((p) => ({
                    ...p,
                    local: { ...p.local, mmproj_file: e.target.value },
                  }))
                }
                placeholder="可选：自动匹配"
              />
            </label>
            <label className="server-config-field">
              <span>模型目录 (models_dir)</span>
              <input
                className="server-config-input"
                value={captionDraft.local.models_dir}
                onChange={(e) =>
                  setCaptionDraft((p) => ({
                    ...p,
                    local: { ...p.local, models_dir: e.target.value },
                  }))
                }
                placeholder="留空自动查找"
              />
            </label>
            <label className="server-config-field">
              <span>llama-server 路径</span>
              <input
                className="server-config-input"
                value={captionDraft.local.llama_server}
                onChange={(e) =>
                  setCaptionDraft((p) => ({
                    ...p,
                    local: { ...p.local, llama_server: e.target.value },
                  }))
                }
                placeholder="留空自动查找"
              />
            </label>
          </div>
        ) : (
          <div className="server-config-grid">
            <label className="server-config-field">
              <span>Base URL</span>
              <input
                className="server-config-input"
                value={captionDraft.openai.base_url || draftUrl}
                onChange={(e) => {
                  const v = e.target.value;
                  setDraftUrl(v);
                  setCaptionDraft((p) => ({
                    ...p,
                    openai: { ...p.openai, base_url: v },
                  }));
                }}
                placeholder="https://api.openai.com/v1"
              />
            </label>
            <label className="server-config-field">
              <span>模型名称</span>
              <input
                className="server-config-input"
                value={captionDraft.openai.model}
                onChange={(e) =>
                  setCaptionDraft((p) => ({
                    ...p,
                    openai: { ...p.openai, model: e.target.value },
                  }))
                }
                placeholder="gpt-4o / qwen-vl-max"
              />
            </label>
            <div className="server-config-field">
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                <span>API Key</span>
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
                placeholder={selected.tokenSet ? '已保存；留空保持不变' : 'sk-…'}
              />
            </div>
            <label className="server-config-field">
              <span>max_tokens</span>
              <input
                type="number"
                min={16}
                max={8192}
                className="server-config-input"
                value={captionDraft.openai.max_tokens}
                onChange={(e) =>
                  setCaptionDraft((p) => ({
                    ...p,
                    openai: {
                      ...p.openai,
                      max_tokens: Number(e.target.value) || 512,
                    },
                  }))
                }
              />
            </label>
            <label className="server-config-field">
              <span>timeout（秒）</span>
              <input
                type="number"
                min={10}
                max={1800}
                className="server-config-input"
                value={captionDraft.openai.timeout}
                onChange={(e) =>
                  setCaptionDraft((p) => ({
                    ...p,
                    openai: {
                      ...p.openai,
                      timeout: Number(e.target.value) || 180,
                    },
                  }))
                }
              />
            </label>
            <label className="server-config-field">
              <span>temperature / top_p</span>
              <div style={{ display: 'flex', gap: 6 }}>
                <input
                  type="number"
                  step={0.1}
                  min={0}
                  max={2}
                  className="server-config-input"
                  style={{ width: '50%' }}
                  value={captionDraft.openai.temperature}
                  onChange={(e) =>
                    setCaptionDraft((p) => ({
                      ...p,
                      openai: {
                        ...p.openai,
                        temperature: Number(e.target.value),
                      },
                    }))
                  }
                />
                <input
                  type="number"
                  step={0.05}
                  min={0}
                  max={1}
                  className="server-config-input"
                  style={{ width: '50%' }}
                  value={captionDraft.openai.top_p}
                  onChange={(e) =>
                    setCaptionDraft((p) => ({
                      ...p,
                      openai: { ...p.openai, top_p: Number(e.target.value) },
                    }))
                  }
                />
              </div>
            </label>
          </div>
        )}
      </div>
    </div>
  );
};
