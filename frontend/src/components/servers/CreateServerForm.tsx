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
  colabAccelOptionLabel,
  gpuDisplayValue,
  gpuOptionLabel,
  KIND_META,
  KIND_ORDER,
} from './serverConfigDefaults';

interface CreateServerFormProps {
  servers: ServerInstance[];
  gpuCatalog: ModalGpuOption[];
  colabCatalog: ColabAcceleratorOption[];
  createKind: ServerKind;
  setCreateKind: React.Dispatch<React.SetStateAction<ServerKind>>;
  createName: string;
  setCreateName: React.Dispatch<React.SetStateAction<string>>;
  createUrl: string;
  setCreateUrl: React.Dispatch<React.SetStateAction<string>>;
  createGpu: string;
  setCreateGpu: React.Dispatch<React.SetStateAction<string>>;
  createProjectDir: string;
  setCreateProjectDir: React.Dispatch<React.SetStateAction<string>>;
  createModelName: string;
  setCreateModelName: React.Dispatch<React.SetStateAction<string>>;
  createCaptionBackend: 'local' | 'openai';
  setCreateCaptionBackend: React.Dispatch<React.SetStateAction<'local' | 'openai'>>;
  createStartCmd: string;
  setCreateStartCmd: React.Dispatch<React.SetStateAction<string>>;
  createMaxShortEdge: number;
  setCreateMaxShortEdge: React.Dispatch<React.SetStateAction<number>>;
  createToken: string;
  setCreateToken: React.Dispatch<React.SetStateAction<string>>;
  createActivate: boolean;
  setCreateActivate: React.Dispatch<React.SetStateAction<boolean>>;
  createColabSession: string;
  setCreateColabSession: React.Dispatch<React.SetStateAction<string>>;
  createColabAccel: string;
  setCreateColabAccel: React.Dispatch<React.SetStateAction<string>>;
  createColabAuthMode: 'oauth2' | 'adc';
  setCreateColabAuthMode: React.Dispatch<React.SetStateAction<'oauth2' | 'adc'>>;
  createColabCliPath: string;
  setCreateColabCliPath: React.Dispatch<React.SetStateAction<string>>;
  createFizgigMode: 'ssh' | 'colab';
  setCreateFizgigMode: React.Dispatch<React.SetStateAction<'ssh' | 'colab'>>;
  createFizgigColabId: string;
  setCreateFizgigColabId: React.Dispatch<React.SetStateAction<string>>;
  createColabLocalPort: number;
  setCreateColabLocalPort: React.Dispatch<React.SetStateAction<number>>;
  onClose: () => void;
  onSubmit: () => Promise<void> | void;
}

export const CreateServerForm: React.FC<CreateServerFormProps> = ({
  servers,
  gpuCatalog,
  colabCatalog,
  createKind,
  setCreateKind,
  createName,
  setCreateName,
  createUrl,
  setCreateUrl,
  createGpu,
  setCreateGpu,
  createProjectDir,
  setCreateProjectDir,
  createModelName,
  setCreateModelName,
  createCaptionBackend,
  setCreateCaptionBackend,
  createStartCmd,
  setCreateStartCmd,
  createMaxShortEdge,
  setCreateMaxShortEdge,
  createToken,
  setCreateToken,
  createActivate,
  setCreateActivate,
  createColabSession,
  setCreateColabSession,
  createColabAccel,
  setCreateColabAccel,
  createColabAuthMode,
  setCreateColabAuthMode,
  createColabCliPath,
  setCreateColabCliPath,
  createFizgigMode,
  setCreateFizgigMode,
  createFizgigColabId,
  setCreateFizgigColabId,
  createColabLocalPort,
  setCreateColabLocalPort,
  onClose,
  onSubmit,
}) => {
  return (
    <div className="flow-modal-backdrop" onClick={onClose}>
      <div
        className="flow-modal-card server-create-modal"
        role="dialog"
        aria-modal="true"
        aria-label="新增服务实例"
        onClick={(e) => e.stopPropagation()}
      >
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 12 }}>
          <h3 style={{ margin: 0, fontFamily: 'var(--font-display)', fontSize: 17, fontWeight: 600 }}>
            新增{KIND_META[createKind].title}实例
          </h3>
          <button type="button" className="mini-icon-btn" onClick={onClose}>
            <MaterialIcon name="close" size={18} />
          </button>
        </div>

        <div className="server-config-grid">
          <label className="server-config-field">
            <span>服务类型</span>
            <FilterSelect
              className="form-field"
              ariaLabel="新增实例服务类型"
              value={createKind}
              onChange={(val) => {
                const k = val as ServerKind;
                setCreateKind(k);
                setCreateUrl(
                  k === 'fizgig'
                    ? 'http://127.0.0.1:18081'
                    : k === 'modal'
                    ? 'https://modal.run/xmsthc/modal-fizgig'
                    : k === 'colab'
                    ? 'https://colab.research.google.com'
                    : k === 'comfyui'
                    ? 'http://127.0.0.1:8188'
                    : 'http://127.0.0.1:8088/v1'
                );
                setCreateGpu(
                  k === 'modal'
                    ? 'L4 (24GB)'
                    : k === 'colab'
                    ? 'T4 (16GB)'
                    : 'NVIDIA RTX 4090 (24GB)'
                );
                setCreateActivate(servers.filter((s) => s.kind === k).length === 0);
              }}
              options={KIND_ORDER.map((k) => ({
                value: k,
                label: KIND_META[k].title,
              }))}
            />
          </label>

          <label className="server-config-field">
            <span>实例名称</span>
            <input
              className="server-config-input"
              aria-label="新增实例名称"
              value={createName}
              onChange={(e) => setCreateName(e.target.value)}
              placeholder={`如：${KIND_META[createKind].title} 备用`}
            />
          </label>

          <label className="server-config-field" style={{ gridColumn: '1 / -1' }}>
            <span>服务地址 (URL)</span>
            <input
              className="server-config-input"
              aria-label="新增实例服务地址"
              value={createUrl}
              onChange={(e) => setCreateUrl(e.target.value)}
            />
          </label>

          {createKind === 'modal' && (
            <>
              <label className="server-config-field" style={{ gridColumn: '1 / -1' }}>
                <span>modal-fizgig 目录</span>
                <input
                  className="server-config-input"
                  value={createProjectDir}
                  onChange={(e) => setCreateProjectDir(e.target.value)}
                  placeholder="~/Projects/…/modal-fizgig"
                />
              </label>
              <label className="server-config-field">
                <span>主选 GPU 规格</span>
                <FilterSelect
                  className="form-field"
                  ariaLabel="新增实例 GPU 规格"
                  value={createGpu}
                  onChange={(val) => setCreateGpu(val)}
                  options={gpuCatalog.map((opt) => ({
                    value: gpuDisplayValue(opt),
                    label: gpuOptionLabel(opt),
                  }))}
                />
              </label>
            </>
          )}

          {createKind === 'colab' && (
            <>
              <label className="server-config-field">
                <span>会话名 (session_name)</span>
                <input
                  className="server-config-input"
                  aria-label="新增 Colab 会话名"
                  value={createColabSession}
                  onChange={(e) => setCreateColabSession(e.target.value)}
                  placeholder="latent-forge"
                />
              </label>
              <label className="server-config-field">
                <span>加速器规格</span>
                <FilterSelect
                  className="form-field"
                  ariaLabel="新增 Colab 加速器规格"
                  value={createColabAccel}
                  onChange={(val) => setCreateColabAccel(val)}
                  options={colabCatalog.map((opt) => ({
                    value: opt.id,
                    label: colabAccelOptionLabel(opt),
                  }))}
                />
              </label>
              <label className="server-config-field">
                <span>认证模式</span>
                <FilterSelect
                  className="form-field"
                  ariaLabel="新增 Colab 认证模式"
                  value={createColabAuthMode}
                  onChange={(val) =>
                    setCreateColabAuthMode(val === 'adc' ? 'adc' : 'oauth2')
                  }
                  options={[
                    { value: 'oauth2', label: 'oauth2（OAuth 浏览器登录）' },
                    { value: 'adc', label: 'adc（gcloud ADC）' },
                  ]}
                />
              </label>
              <label className="server-config-field">
                <span>Colab CLI 路径（可选）</span>
                <input
                  className="server-config-input"
                  value={createColabCliPath}
                  onChange={(e) => setCreateColabCliPath(e.target.value)}
                  placeholder="留空自动查找 colab"
                />
              </label>
            </>
          )}

          {createKind === 'fizgig' && (
            <>
              <label className="server-config-field" style={{ gridColumn: '1 / -1' }}>
                <span>部署后端</span>
                <FilterSelect
                  className="form-field"
                  ariaLabel="新增 Fizgig 部署后端"
                  value={createFizgigMode}
                  onChange={(val) => {
                    const m = val === 'colab' ? 'colab' : 'ssh';
                    setCreateFizgigMode(m);
                    if (m === 'colab') {
                      setCreateUrl(`http://127.0.0.1:${createColabLocalPort || 18082}`);
                      if (!createFizgigColabId) {
                        setCreateFizgigColabId(servers.find((s) => s.kind === 'colab')?.id || '');
                      }
                    } else {
                      setCreateUrl('http://127.0.0.1:18081');
                    }
                  }}
                  options={[
                    { value: 'ssh', label: '本机 / SSH / Modal（URL 指向 *.modal.run 自动关联 Modal）' },
                    { value: 'colab', label: 'Google Colab（Drive 缓存 + SSH 隧道 + HF 归档）' },
                  ]}
                />
              </label>
              {createFizgigMode === 'colab' ? (
                <>
                  <label className="server-config-field">
                    <span>绑定 Colab 实例</span>
                    <FilterSelect
                      className="form-field"
                      ariaLabel="新增 Fizgig 绑定 Colab 实例"
                      value={createFizgigColabId}
                      onChange={(val) => setCreateFizgigColabId(val)}
                      options={servers
                        .filter((s) => s.kind === 'colab')
                        .map((cs) => ({
                          value: cs.id,
                          label: `${cs.name}（${cs.gpu || 'GPU'}）`,
                        }))}
                    />
                  </label>
                  <label className="server-config-field">
                    <span>本地隧道端口</span>
                    <input
                      type="number"
                      min={1024}
                      max={65535}
                      className="server-config-input"
                      value={createColabLocalPort}
                      onChange={(e) => {
                        const port = Number(e.target.value) || 18082;
                        setCreateColabLocalPort(port);
                        setCreateUrl(`http://127.0.0.1:${port}`);
                      }}
                    />
                  </label>
                </>
              ) : (
                <label className="server-config-field">
                  <span>GPU 规格</span>
                  <input
                    className="server-config-input"
                    value={createGpu}
                    onChange={(e) => setCreateGpu(e.target.value)}
                  />
                </label>
              )}
            </>
          )}

          {createKind === 'comfyui' && (
            <label className="server-config-field">
              <span>短边上限 (px)</span>
              <input
                type="number"
                min={512}
                max={4096}
                className="server-config-input"
                value={createMaxShortEdge}
                onChange={(e) => setCreateMaxShortEdge(Number(e.target.value) || 1280)}
              />
            </label>
          )}

          {createKind === 'caption' && (
            <>
              <label className="server-config-field">
                <span>后端类型</span>
                <FilterSelect
                  className="form-field"
                  ariaLabel="新增打标后端类型"
                  value={createCaptionBackend}
                  onChange={(val) =>
                    setCreateCaptionBackend(val === 'openai' ? 'openai' : 'local')
                  }
                  options={[
                    { value: 'local', label: '内置 JoyCaption' },
                    { value: 'openai', label: 'OpenAI 兼容 LLM' },
                  ]}
                />
              </label>
              <label className="server-config-field">
                <span>模型名称</span>
                <input
                  className="server-config-input"
                  value={createModelName}
                  onChange={(e) => setCreateModelName(e.target.value)}
                  placeholder="llama-joycaption-beta-one-Q4_K"
                />
              </label>
            </>
          )}

          <label
            className="server-config-field"
            style={createKind === 'caption' ? { gridColumn: '1 / -1' } : undefined}
          >
            <span>鉴权 Token / API Key（可选）</span>
            <input
              type="password"
              className="server-config-input"
              value={createToken}
              onChange={(e) => setCreateToken(e.target.value)}
              placeholder="留空则沿用默认鉴权"
            />
          </label>

          {createKind === 'fizgig' && (
            <label className="server-config-field" style={{ gridColumn: '1 / -1' }}>
              <span>启动命令（可选）</span>
              <input
                className="server-config-input"
                value={createStartCmd}
                onChange={(e) => setCreateStartCmd(e.target.value)}
                placeholder="bash /opt/aigate/20_start_fizgig.sh"
              />
            </label>
          )}
        </div>

        <div className="server-create-footer">
          <label style={{ display: 'inline-flex', alignItems: 'center', gap: 7, fontSize: 12.5, cursor: 'pointer' }}>
            <input
              type="checkbox"
              checked={createActivate}
              onChange={(e) => setCreateActivate(e.target.checked)}
            />
            <span>创建后设为当前默认实例</span>
          </label>

          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <button
              type="button"
              className="server-config-btn"
              style={{ height: 34, padding: '0 14px' }}
              onClick={onClose}
            >
              取消
            </button>
            <button
              type="button"
              className="editor-primary-pill"
              style={{ height: 34, padding: '0 16px', fontSize: 12.5 }}
              onClick={onSubmit}
            >
              保存并添加实例
            </button>
          </div>
        </div>
      </div>
    </div>
  );
};
