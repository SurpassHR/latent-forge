import React, { useEffect, useState } from 'react';
import type {
  CaptionServerConfig,
  ColabServerConfig,
  ComfyServerConfig,
  FizgigServerConfig,
  ModalServerConfig,
  ServerInstance,
  ServerKind,
} from '../types/flow';
import { MaterialIcon } from './MaterialIcon';
import {
  colabAccelDisplayValue,
  colabSessionSummary,
  defaultCaptionConfig,
  defaultColabConfig,
  defaultComfyConfig,
  defaultFizgigConfig,
  defaultModalConfig,
  fizgigDeployKind,
  gpuDisplayValue,
  instanceSummaryEndpoint,
  KIND_META,
  KIND_ORDER,
  openableWebUrl,
  shortGpuId,
  STATUS_LABELS,
  type ServerCreateInput,
  type ServerPatch,
} from './servers/serverConfigDefaults';
import { useServerGpuCatalog } from './servers/useServerGpuCatalog';
import { useServersTab } from './servers/useServersTab';
import { ServersOverview } from './servers/ServersOverview';
import { FizgigServerDetail } from './servers/FizgigServerDetail';
import { ModalServerDetail } from './servers/ModalServerDetail';
import { ColabServerDetail } from './servers/ColabServerDetail';
import { ComfyuiServerDetail } from './servers/ComfyuiServerDetail';
import { CaptionServerDetail } from './servers/CaptionServerDetail';
import { CreateServerForm } from './servers/CreateServerForm';
import { ServerLogModal } from './servers/ServerLogModal';

interface ServersViewProps {
  servers: ServerInstance[];
  onTest: (id: string) => Promise<void> | void;
  onTogglePower: (id: string) => Promise<void> | void;
  onRelease?: (id: string) => Promise<void> | void;
  onConfirmDriveAuth?: (id: string) => Promise<void> | void;
  onSelect: (id: string) => Promise<void> | void;
  onUpdate: (id: string, patch: ServerPatch) => Promise<void> | void;
  onAdd: (input: ServerCreateInput) => Promise<ServerInstance | null>;
  onDelete?: (id: string) => Promise<void> | void;
}
export const ServersView: React.FC<ServersViewProps> = ({
  servers,
  onTest,
  onTogglePower,
  onRelease,
  onConfirmDriveAuth,
  onSelect,
  onUpdate,
  onAdd,
  onDelete,
}) => {
  const { activeTab, setActiveTab } = useServersTab();
  const { gpuCatalog, colabCatalog } = useServerGpuCatalog();
  const [selectedByKind, setSelectedByKind] = useState<Partial<Record<ServerKind, string>>>({});
  const [busyId, setBusyId] = useState('');
  const [colabSessionBusy, setColabSessionBusy] = useState('');
  const [colabSessionError, setColabSessionError] = useState('');
  const [logModalServerId, setLogModalServerId] = useState<string | null>(null);

  // Create new instance modal state
  const [createOpen, setCreateOpen] = useState(false);
  const [createKind, setCreateKind] = useState<ServerKind>('fizgig');
  const [createName, setCreateName] = useState('');
  const [createUrl, setCreateUrl] = useState('');
  const [createGpu, setCreateGpu] = useState('L4 (24GB)');
  const [createProjectDir, setCreateProjectDir] = useState('');
  const [createModelName, setCreateModelName] = useState('');
  const [createCaptionBackend, setCreateCaptionBackend] = useState<'local' | 'openai'>('local');
  const [createStartCmd, setCreateStartCmd] = useState('');
  const [createMaxShortEdge, setCreateMaxShortEdge] = useState(1280);
  const [createToken, setCreateToken] = useState('');
  const [createActivate, setCreateActivate] = useState(false);
  const [createColabSession, setCreateColabSession] = useState('latent-forge');
  const [createColabAccel, setCreateColabAccel] = useState('T4');
  const [createColabAuthMode, setCreateColabAuthMode] = useState<'oauth2' | 'adc'>('oauth2');
  const [createColabCliPath, setCreateColabCliPath] = useState('');
  const [createFizgigMode, setCreateFizgigMode] = useState<'ssh' | 'colab'>('ssh');
  const [createFizgigColabId, setCreateFizgigColabId] = useState('');
  const [createColabLocalPort, setCreateColabLocalPort] = useState(18082);

  // Per-instance editor drafts hydrated when active tab / selected instance changes
  const [draftName, setDraftName] = useState('');
  const [draftUrl, setDraftUrl] = useState('');
  const [draftGpu, setDraftGpu] = useState('');
  const [draftToken, setDraftToken] = useState('');
  const [draftClearToken, setDraftClearToken] = useState(false);
  const [draftPassword, setDraftPassword] = useState('');
  const [draftClearPassword, setDraftClearPassword] = useState(false);
  const [fizgigDraft, setFizgigDraft] = useState<FizgigServerConfig>(() => defaultFizgigConfig());
  const [modalDraft, setModalDraft] = useState<ModalServerConfig>(() => defaultModalConfig());
  const [colabDraft, setColabDraft] = useState<ColabServerConfig>(() => defaultColabConfig());
  const [comfyDraft, setComfyDraft] = useState<ComfyServerConfig>(() => defaultComfyConfig());
  const [captionDraft, setCaptionDraft] = useState<CaptionServerConfig>(() => defaultCaptionConfig());

  useEffect(() => {
    if (!createOpen && !logModalServerId) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape' || e.isComposing || e.keyCode === 229) return;
      e.preventDefault();
      e.stopImmediatePropagation();
      if (logModalServerId) {
        setLogModalServerId(null);
      } else {
        setCreateOpen(false);
      }
    };
    window.addEventListener('keydown', onKey, true);
    return () => window.removeEventListener('keydown', onKey, true);
  }, [createOpen, logModalServerId]);

  const logModalServer = logModalServerId
    ? servers.find((s) => s.id === logModalServerId) || null
    : null;

  const currentKind: ServerKind | null = activeTab === 'all' ? null : activeTab;
  const kindServers = currentKind ? servers.filter((s) => s.kind === currentKind) : [];
  const selectedId = currentKind ? selectedByKind[currentKind] : undefined;
  const selected =
    (selectedId && kindServers.find((s) => s.id === selectedId)) ||
    kindServers.find((s) => s.active) ||
    kindServers[0] ||
    null;
  const currentActive = kindServers.find((s) => s.active) || null;

  useEffect(() => {
    if (!selected) return;
    setDraftName(selected.name);
    setDraftUrl(selected.url);
    setDraftGpu(selected.gpu || '');
    setDraftToken('');
    setDraftClearToken(false);
    setDraftPassword('');
    setDraftClearPassword(false);
    if (selected.kind === 'fizgig') setFizgigDraft(defaultFizgigConfig(selected));
    if (selected.kind === 'modal') setModalDraft(defaultModalConfig(selected));
    if (selected.kind === 'colab') setColabDraft(defaultColabConfig(selected));
    if (selected.kind === 'comfyui') setComfyDraft(defaultComfyConfig(selected));
    if (selected.kind === 'caption') setCaptionDraft(defaultCaptionConfig(selected));
  }, [
    selected?.id,
    selected?.name,
    selected?.url,
    selected?.gpu,
    selected?.autoStopIdle,
    selected?.modelName,
    selected?.tokenSet,
    selected?.passwordSet,
    JSON.stringify(selected?.config || {}),
  ]);

  const onlineCount = servers.filter((s) => s.status === 'online').length;
  const anyTransition = servers.some((s) => s.status === 'starting' || s.status === 'stopping');
  const summaryTone = anyTransition ? 'starting' : onlineCount > 0 ? 'online' : 'offline';

  const openCreateFor = (kind: ServerKind) => {
    const existing = servers.filter((s) => s.kind === kind).length;
    setCreateKind(kind);
    setCreateName('');
    setCreateUrl(
      kind === 'fizgig'
        ? 'http://127.0.0.1:18081'
        : kind === 'modal'
        ? 'https://modal.run/xmsthc/modal-fizgig'
        : kind === 'colab'
        ? 'https://colab.research.google.com'
        : kind === 'comfyui'
        ? 'http://127.0.0.1:8188'
        : 'http://127.0.0.1:8088/v1'
    );
    setCreateGpu(
      kind === 'modal'
        ? 'L4 (24GB)'
        : kind === 'colab'
        ? 'T4 (16GB)'
        : kind === 'comfyui'
        ? 'T4 (1280px)'
        : 'NVIDIA RTX 4090 (24GB)'
    );
    setCreateColabSession('latent-forge');
    setCreateColabAccel('T4');
    setCreateColabAuthMode('oauth2');
    setCreateColabCliPath('');
    setCreateFizgigMode('ssh');
    setCreateFizgigColabId(servers.find((s) => s.kind === 'colab')?.id || '');
    setCreateColabLocalPort(18082);
    setCreateProjectDir('');
    setCreateModelName(kind === 'caption' ? 'llama-joycaption-beta-one-Q4_K' : '');
    setCreateCaptionBackend('local');
    setCreateStartCmd('');
    setCreateMaxShortEdge(1280);
    setCreateToken('');
    setCreateActivate(existing === 0);
    setCreateOpen(true);
  };

  const handleSaveSelected = async (runTestAfter: boolean) => {
    if (!selected) return;
    setBusyId(selected.id);
    try {
      const patch: ServerPatch = {
        name: draftName.trim() || selected.name,
        url: draftUrl.trim() || selected.url,
      };
      if (draftClearToken) patch.clearToken = true;
      else if (draftToken.trim()) patch.token = draftToken.trim();

      if (draftClearPassword) patch.clearPassword = true;
      else if (draftPassword.trim()) patch.password = draftPassword.trim();

      if (selected.kind === 'fizgig') {
        patch.gpu = draftGpu.trim();
        patch.config = fizgigDraft as unknown as Record<string, unknown>;
      } else if (selected.kind === 'modal') {
        const matchedOpt = gpuCatalog.find((g) => g.id === modalDraft.gpu);
        patch.gpu = matchedOpt ? gpuDisplayValue(matchedOpt) : `${modalDraft.gpu}`;
        patch.autoStopIdle = modalDraft.auto_stop;
        patch.config = modalDraft as unknown as Record<string, unknown>;
      } else if (selected.kind === 'colab') {
        const matchedOpt = colabCatalog.find((g) => g.id === colabDraft.accelerator);
        patch.gpu = matchedOpt ? colabAccelDisplayValue(matchedOpt) : colabDraft.accelerator;
        patch.autoStopIdle = colabDraft.auto_stop;
        patch.config = colabDraft as unknown as Record<string, unknown>;
      } else if (selected.kind === 'comfyui') {
        patch.gpu = draftGpu.trim();
        patch.config = comfyDraft as unknown as Record<string, unknown>;
      } else if (selected.kind === 'caption') {
        patch.modelName =
          captionDraft.backend === 'openai'
            ? captionDraft.openai.model.trim()
            : captionDraft.local.model_file.trim();
        if (captionDraft.backend === 'openai' && captionDraft.openai.base_url.trim()) {
          patch.url = captionDraft.openai.base_url.trim();
        }
        patch.config = captionDraft as unknown as Record<string, unknown>;
      }

      await onUpdate(selected.id, patch);
      if (runTestAfter) {
        await onTest(selected.id);
      }
    } finally {
      setBusyId('');
    }
  };

  const handleCreateSubmit = async () => {
    const kind = createKind;
    let config: Record<string, unknown> = {};
    let modelName: string | undefined;
    let gpu: string | undefined = createGpu.trim() || undefined;
    let url = createUrl.trim();

    if (kind === 'fizgig') {
      if (createFizgigMode === 'colab') {
        const port = Math.max(1024, Number(createColabLocalPort) || 18082);
        const linkedColab = servers.find((s) => s.id === createFizgigColabId);
        gpu = linkedColab?.gpu || gpu;
        config = {
          launcher_mode: 'colab',
          launcher: { start_command: '' },
          colab_fizgig: {
            colab_server_id: createFizgigColabId,
            local_port: port,
            remote_port: 8081,
            drive_mount: false,
            drive_cache_dir: '/content/drive/MyDrive/fizgig_cache',
            model_families: 'moss_image,krea2',
            prefetch_models: false,
            ssh_identity: '',
            auto_stop_after_train: true,
            modal_project_dir: '',
          },
        };
        url = url || `http://127.0.0.1:${port}`;
      } else {
        config = { launcher_mode: 'ssh', launcher: { start_command: createStartCmd.trim() } };
        url = url || 'http://127.0.0.1:18081';
      }
    } else if (kind === 'modal') {
      const shortId = shortGpuId(createGpu);
      config = {
        project_dir: createProjectDir.trim(),
        gpu: shortId,
        auto_gpu: true,
        auto_stop: true,
      };
      url = url || 'https://modal.run/xmsthc/modal-fizgig';
    } else if (kind === 'colab') {
      const matchedOpt = colabCatalog.find((g) => g.id === createColabAccel);
      gpu = matchedOpt ? colabAccelDisplayValue(matchedOpt) : createColabAccel;
      config = {
        cli_path: createColabCliPath.trim(),
        session_name: createColabSession.trim() || 'latent-forge',
        accelerator: createColabAccel,
        high_mem: false,
        auth_mode: createColabAuthMode,
        auto_stop: true,
        idle_timeout_minutes: 60,
        startup_timeout_seconds: 300,
        fizgig_enabled: false,
      };
      url = url || 'https://colab.research.google.com';
    } else if (kind === 'comfyui') {
      config = { max_short_edge: createMaxShortEdge, color_correction: 'lab' };
      url = url || 'http://127.0.0.1:8188';
    } else if (kind === 'caption') {
      gpu = undefined;
      modelName = createModelName.trim() || undefined;
      if (createCaptionBackend === 'openai') {
        config = {
          backend: 'openai',
          openai: { base_url: url || 'https://api.openai.com/v1', model: modelName || 'gpt-4o' },
        };
      } else {
        config = {
          backend: 'local',
          local: { model_file: modelName || '', port: 8088 },
        };
      }
      url = url || 'http://127.0.0.1:8088/v1';
    }

    const created = await onAdd({
      kind,
      name: createName.trim() || `${KIND_META[kind].title} 实例`,
      url,
      gpu,
      modelName,
      autoStopIdle: kind === 'modal' || kind === 'colab' ? true : undefined,
      token: createToken.trim() || undefined,
      activate: createActivate,
      config,
    });
    setCreateOpen(false);
    if (created) {
      setActiveTab(created.kind);
      setSelectedByKind((prev) => ({ ...prev, [created.kind]: created.id }));
    }
  };

  return (
    <div className="workspace-scroll" style={{ paddingBottom: 100 }}>
      {/* Page Header */}
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          gap: 12,
          marginBottom: 18,
          flexWrap: 'wrap',
        }}
      >
        <div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
            <h2 style={{ margin: 0, fontFamily: 'var(--font-display)', fontSize: 20, fontWeight: 500 }}>
              服务状态 · 多实例管理
            </h2>
            <span className={`nav-status-badge ${summaryTone}`} style={{ marginLeft: 0 }}>
              <span className={`status-dot ${summaryTone}`} />
              在线 {onlineCount}/{servers.length}
            </span>
          </div>
          <div style={{ fontSize: 12.5, color: 'rgba(255,255,255,0.58)', marginTop: 4 }}>
            支持为 Fizgig / Modal / Colab / ComfyUI / 打标服务分别添加、切换与配置多个实例，可随时指定当前默认节点
          </div>
        </div>

        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <button
            type="button"
            style={{
              height: 34,
              padding: '0 14px',
              borderRadius: 999,
              background: 'rgba(255,255,255,0.08)',
              fontSize: 12.5,
              display: 'inline-flex',
              alignItems: 'center',
              gap: 6,
            }}
            onClick={() => (currentKind ? kindServers : servers).forEach((srv) => onTest(srv.id))}
          >
            <MaterialIcon name="network_check" size={16} />
            <span>{currentKind ? '检测本类全部' : '全部检测'}</span>
          </button>
          <button
            type="button"
            className="editor-primary-pill"
            onClick={() => openCreateFor(currentKind || 'fizgig')}
          >
            <MaterialIcon name="add" size={16} />
            <span>新增实例</span>
          </button>
        </div>
      </div>

      {/* Category Filter / Panel Switcher Tabs */}
      <div className="segmented-group" style={{ gridTemplateColumns: 'repeat(6, 1fr)', marginBottom: 16 }}>
        <button
          type="button"
          className={`segmented-btn ${activeTab === 'all' ? 'active' : ''}`}
          onClick={() => setActiveTab('all')}
        >
          全部服务 ({servers.length})
        </button>
        {KIND_ORDER.map((kind) => {
          const count = servers.filter((s) => s.kind === kind).length;
          return (
            <button
              key={kind}
              type="button"
              className={`segmented-btn ${activeTab === kind ? 'active' : ''}`}
              onClick={() => setActiveTab(kind)}
            >
              {KIND_META[kind].tabLabel} ({count})
            </button>
          );
        })}
      </div>

      {/* Overview Mode: Multi-Instance Status Cards grouped by kind */}
      {activeTab === 'all' && (
        <ServersOverview
          servers={servers}
          gpuCatalog={gpuCatalog}
          colabCatalog={colabCatalog}
          onTest={onTest}
          onTogglePower={onTogglePower}
          onRelease={onRelease}
          onConfirmDriveAuth={onConfirmDriveAuth}
          onSelect={onSelect}
          onUpdate={onUpdate}
          openCreateFor={openCreateFor}
          setActiveTab={setActiveTab}
          setSelectedByKind={setSelectedByKind}
          setLogModalServerId={setLogModalServerId}
        />
      )}

      {/* Two-Column Master-Detail Multi-Instance Config Mode (modeled on main) */}
      {currentKind && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
          <div className="server-master-detail">
            {/* Left Column: Instance List */}
            <aside className="server-master-col" aria-label={`${KIND_META[currentKind].title}实例列表`}>
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 10 }}>
                <span className="server-kicker">INSTANCES ({kindServers.length})</span>
                <button
                  type="button"
                  className="server-config-btn"
                  style={{ height: 26, padding: '0 10px', fontSize: 11.5 }}
                  onClick={() => openCreateFor(currentKind)}
                >
                  <MaterialIcon name="add" size={14} />
                  <span>新增</span>
                </button>
              </div>

              <div className="server-instance-list">
                {kindServers.map((item) => {
                  const st = STATUS_LABELS[item.status];
                  const isSel = selected?.id === item.id;
                  const fzCfg = item.kind === 'fizgig' ? defaultFizgigConfig(item) : null;
                  const mdCfg = item.kind === 'modal' ? defaultModalConfig(item) : null;
                  const colabCfg = item.kind === 'colab' ? defaultColabConfig(item) : null;
                  const capCfg = item.kind === 'caption' ? defaultCaptionConfig(item) : null;
                  return (
                    <button
                      key={item.id}
                      type="button"
                      className={`server-instance-card ${isSel ? 'selected' : ''}`}
                      onClick={() =>
                        setSelectedByKind((prev) => ({ ...prev, [currentKind]: item.id }))
                      }
                    >
                      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 6, width: '100%' }}>
                        <div style={{ display: 'flex', alignItems: 'center', gap: 6, minWidth: 0 }}>
                          <span className={`status-dot ${item.status}`} />
                          <strong style={{ fontSize: 13, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                            {item.name}
                          </strong>
                        </div>
                        {item.active && <span className="forge-micro-badge captioned">当前</span>}
                      </div>

                      <code className="server-instance-code">{instanceSummaryEndpoint(item)}</code>

                      <div style={{ display: 'flex', alignItems: 'center', gap: 5, flexWrap: 'wrap' }}>
                        <span className="forge-micro-badge" style={{ color: st.color }}>
                          {st.label}
                        </span>
                        {item.tokenSet && <span className="forge-micro-badge">令牌</span>}
                        {fzCfg && (() => {
                          const deploy = fizgigDeployKind(item);
                          return (
                            <>
                              <span className={`forge-micro-badge ${deploy === 'colab' ? 'captioned' : ''}`}>
                                {deploy === 'colab' ? 'Google Colab' : deploy === 'modal' ? 'Modal' : '本机 / SSH'}
                              </span>
                              {deploy === 'ssh' && fzCfg.launcher.start_command && (
                                <span className="forge-micro-badge">启动器</span>
                              )}
                            </>
                          );
                        })()}
                        {mdCfg && (
                          <span className="forge-micro-badge">
                            {mdCfg.auto_gpu ? `自动 · ${mdCfg.gpu}` : mdCfg.gpu}
                          </span>
                        )}
                        {colabCfg && (
                          <span className="forge-micro-badge">
                            {colabCfg.accelerator}
                          </span>
                        )}
                        {item.kind === 'colab' && item.runtime?.authenticated === true && (
                          <span className="forge-micro-badge captioned">已认证</span>
                        )}
                        {item.kind === 'colab' && item.runtime?.authenticated === false && (
                          <span className="forge-micro-badge warn">未登录</span>
                        )}
                        {capCfg && (
                          <span className="forge-micro-badge">
                            {capCfg.backend === 'openai' ? 'OpenAI 兼容' : '内置 JoyCaption'}
                          </span>
                        )}
                      </div>
                    </button>
                  );
                })}
              </div>
            </aside>

            {/* Right Column: Selected Instance Configuration Form */}
            <section className="server-detail-col" aria-label="实例配置详情">
              {selected ? (
                <>
                  <div
                    style={{
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'space-between',
                      gap: 10,
                      flexWrap: 'wrap',
                      paddingBottom: 12,
                      borderBottom: '1px solid rgba(255,255,255,0.08)',
                    }}
                  >
                    <div>
                      <span className="server-kicker">INSTANCE</span>
                      <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginTop: 2 }}>
                        <h3 style={{ margin: 0, fontFamily: 'var(--font-display)', fontSize: 16.5 }}>
                          {selected.name}
                        </h3>
                        <span className={`forge-micro-badge ${selected.active ? 'captioned' : ''}`}>
                          {selected.active ? '当前实例' : '备用实例'}
                        </span>
                        <span
                          className="forge-micro-badge"
                          style={{ color: STATUS_LABELS[selected.status].color }}
                        >
                          {STATUS_LABELS[selected.status].label}
                        </span>
                        {selected.runtime?.keepalive && (
                          <span
                            className="forge-micro-badge"
                            style={{
                              background: 'rgba(253,214,99,0.12)',
                              borderColor: 'rgba(253,214,99,0.38)',
                              color: '#fdd663',
                            }}
                            title="已保留 Colab 资源：空闲自动停止与训练结束自动释放已拦截"
                          >
                            ● 保留资源
                          </span>
                        )}
                        {selected.kind === 'colab' && (() => {
                          const sInfo = colabSessionSummary(selected);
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
                              style={{ color: 'rgba(255,255,255,0.5)' }}
                            >
                              ○ 无活动会话
                            </span>
                          );
                        })()}
                      </div>
                    </div>

                    <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                      <button
                        type="button"
                        className="server-config-btn"
                        onClick={() => onTest(selected.id)}
                      >
                        <MaterialIcon name="refresh" size={14} />
                        <span>检测连通性</span>
                      </button>
                      {(selected.kind === 'colab' || selected.kind === 'modal') && (
                        <button
                          type="button"
                          className="server-config-btn"
                          onClick={() => setLogModalServerId(selected.id)}
                          title={selected.kind === 'colab' ? '查看 Colab CLI 日志' : '查看运行日志'}
                        >
                          <MaterialIcon name="terminal" size={14} />
                          <span>CLI 日志</span>
                        </button>
                      )}
                      {(() => {
                        const webUrl = openableWebUrl(selected);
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
                            <span>{selected.kind === 'colab' ? (selected.runtime?.fizgigReady ? '打开 Fizgig' : '打开 Colab') : '打开 Web'}</span>
                          </a>
                        );
                      })()}
                      {selected.kind === 'colab' &&
                        onConfirmDriveAuth &&
                        selected.runtime?.driveAuthWaiting && (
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
                            onClick={() => onConfirmDriveAuth(selected.id)}
                          >
                            <MaterialIcon name="check_circle" size={14} />
                            <span>我已授权，继续挂载</span>
                          </button>
                        )}
                      {selected.kind === 'colab' &&
                        onRelease &&
                        colabSessionSummary(selected).hasActive &&
                        selected.status !== 'online' &&
                        selected.status !== 'starting' &&
                        selected.status !== 'stopping' && (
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
                            onClick={() => onRelease(selected.id)}
                          >
                            <MaterialIcon name="stop_circle" size={14} />
                            <span>释放会话</span>
                          </button>
                        )}
                      {(selected.kind === 'modal' || selected.kind === 'colab' || selected.kind === 'fizgig') && (
                        <button
                          type="button"
                          className="editor-primary-pill"
                          disabled={(selected.kind === 'modal' || selected.kind === 'colab') && selected.status === 'stopping'}
                          style={{
                            height: 30,
                            padding: '0 13px',
                            fontSize: 12,
                            background:
                              selected.status === 'online' || selected.status === 'starting'
                                ? 'rgba(242,139,130,0.2)'
                                : selected.status === 'stopping'
                                ? 'rgba(253,214,99,0.16)'
                                : '#fff',
                            color:
                              selected.status === 'online' || selected.status === 'starting'
                                ? '#f28b82'
                                : selected.status === 'stopping'
                                ? '#fdd663'
                                : '#000',
                          }}
                          onClick={() => onTogglePower(selected.id)}
                        >
                          {selected.kind === 'modal' || selected.kind === 'colab'
                            ? selected.status === 'online'
                              ? '停止释放'
                              : selected.status === 'starting'
                              ? '取消停止'
                              : selected.status === 'stopping'
                              ? '停止中…'
                              : '唤醒启动'
                            : selected.status === 'online'
                            ? '停止释放'
                            : '唤醒启动'}
                        </button>
                      )}
                    </div>
                  </div>

                  {/* Per-kind Forms */}
                  {/* Per-kind Forms */}
                  {selected.kind === 'fizgig' && (
                    <FizgigServerDetail
                      selected={selected}
                      servers={servers}
                      draftName={draftName}
                      setDraftName={setDraftName}
                      draftUrl={draftUrl}
                      setDraftUrl={setDraftUrl}
                      draftGpu={draftGpu}
                      setDraftGpu={setDraftGpu}
                      draftToken={draftToken}
                      setDraftToken={setDraftToken}
                      draftClearToken={draftClearToken}
                      setDraftClearToken={setDraftClearToken}
                      draftPassword={draftPassword}
                      setDraftPassword={setDraftPassword}
                      draftClearPassword={draftClearPassword}
                      setDraftClearPassword={setDraftClearPassword}
                      fizgigDraft={fizgigDraft}
                      setFizgigDraft={setFizgigDraft}
                    />
                  )}

                  {selected.kind === 'modal' && (
                    <ModalServerDetail
                      selected={selected}
                      draftName={draftName}
                      setDraftName={setDraftName}
                      draftUrl={draftUrl}
                      setDraftUrl={setDraftUrl}
                      draftToken={draftToken}
                      setDraftToken={setDraftToken}
                      draftClearToken={draftClearToken}
                      setDraftClearToken={setDraftClearToken}
                      modalDraft={modalDraft}
                      setModalDraft={setModalDraft}
                      gpuCatalog={gpuCatalog}
                    />
                  )}

                  {selected.kind === 'colab' && (
                    <ColabServerDetail
                      selected={selected}
                      servers={servers}
                      draftName={draftName}
                      setDraftName={setDraftName}
                      colabDraft={colabDraft}
                      setColabDraft={setColabDraft}
                      colabCatalog={colabCatalog}
                      colabSessionBusy={colabSessionBusy}
                      setColabSessionBusy={setColabSessionBusy}
                      colabSessionError={colabSessionError}
                      setColabSessionError={setColabSessionError}
                      setActiveTab={setActiveTab}
                      setSelectedByKind={setSelectedByKind}
                    />
                  )}

                  {selected.kind === 'comfyui' && (
                    <ComfyuiServerDetail
                      selected={selected}
                      draftName={draftName}
                      setDraftName={setDraftName}
                      draftUrl={draftUrl}
                      setDraftUrl={setDraftUrl}
                      draftGpu={draftGpu}
                      setDraftGpu={setDraftGpu}
                      draftToken={draftToken}
                      setDraftToken={setDraftToken}
                      draftClearToken={draftClearToken}
                      setDraftClearToken={setDraftClearToken}
                      comfyDraft={comfyDraft}
                      setComfyDraft={setComfyDraft}
                    />
                  )}

                  {selected.kind === 'caption' && (
                    <CaptionServerDetail
                      selected={selected}
                      draftName={draftName}
                      setDraftName={setDraftName}
                      draftUrl={draftUrl}
                      setDraftUrl={setDraftUrl}
                      draftToken={draftToken}
                      setDraftToken={setDraftToken}
                      draftClearToken={draftClearToken}
                      setDraftClearToken={setDraftClearToken}
                      captionDraft={captionDraft}
                      setCaptionDraft={setCaptionDraft}
                    />
                  )}

                  {/* Save & Test Bar */}
                  <div className="server-config-actions">
                    <button
                      type="button"
                      className="server-config-btn"
                      disabled={busyId === selected.id}
                      onClick={() => handleSaveSelected(false)}
                      style={{
                        background: 'rgba(168, 199, 250, 0.16)',
                        borderColor: 'rgba(168, 199, 250, 0.35)',
                        color: '#a8c7fa',
                      }}
                    >
                      <MaterialIcon name="check" size={14} />
                      <span>{busyId === selected.id ? '保存中…' : '保存修改'}</span>
                    </button>
                    <button
                      type="button"
                      className="editor-primary-pill"
                      style={{ height: 30, fontSize: 12 }}
                      disabled={busyId === selected.id}
                      onClick={() => handleSaveSelected(true)}
                    >
                      保存并检测
                    </button>
                  </div>
                </>
              ) : (
                <div style={{ padding: 24, textAlign: 'center', color: 'rgba(255,255,255,0.55)' }}>
                  选择左侧实例进行编辑，或点击「新增」创建一个实例。
                </div>
              )}
            </section>
          </div>

          {/* Bottom CURRENT INSTANCE Bar */}
          <div className="server-default-bar">
            <div style={{ display: 'flex', flexDirection: 'column', gap: 3, minWidth: 0 }}>
              <span className="server-kicker">CURRENT INSTANCE</span>
              <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
                <strong style={{ fontSize: 14 }}>{currentActive?.name || '未选择实例'}</strong>
                <code className="server-instance-code" style={{ maxWidth: 460 }}>
                  {currentActive ? instanceSummaryEndpoint(currentActive) : '没有当前实例'}
                </code>
              </div>
            </div>
            <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
              <button
                type="button"
                className="server-config-btn"
                disabled={
                  !selected ||
                  (currentKind === 'colab' ? kindServers.length === 0 : kindServers.length <= 1) ||
                  !onDelete
                }
                title={
                  currentKind !== 'colab' && kindServers.length <= 1
                    ? '至少保留一个实例'
                    : '删除所选实例'
                }
                style={{
                  color:
                    currentKind !== 'colab' && kindServers.length <= 1
                      ? undefined
                      : 'var(--foreground-danger)',
                }}
                onClick={() => {
                  if (
                    selected &&
                    (currentKind === 'colab' ? kindServers.length > 0 : kindServers.length > 1) &&
                    onDelete
                  ) {
                    void onDelete(selected.id);
                  }
                }}
              >
                <MaterialIcon name="delete" size={14} />
                <span>删除</span>
              </button>
              <button
                type="button"
                className="editor-primary-pill"
                style={{ height: 30, fontSize: 12 }}
                disabled={!selected || selected.active}
                onClick={() => {
                  if (selected && !selected.active) {
                    void onSelect(selected.id);
                  }
                }}
              >
                设为当前
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Create Instance Modal */}
      {createOpen && (
        <CreateServerForm
          servers={servers}
          gpuCatalog={gpuCatalog}
          colabCatalog={colabCatalog}
          createKind={createKind}
          setCreateKind={setCreateKind}
          createName={createName}
          setCreateName={setCreateName}
          createUrl={createUrl}
          setCreateUrl={setCreateUrl}
          createGpu={createGpu}
          setCreateGpu={setCreateGpu}
          createProjectDir={createProjectDir}
          setCreateProjectDir={setCreateProjectDir}
          createModelName={createModelName}
          setCreateModelName={setCreateModelName}
          createCaptionBackend={createCaptionBackend}
          setCreateCaptionBackend={setCreateCaptionBackend}
          createStartCmd={createStartCmd}
          setCreateStartCmd={setCreateStartCmd}
          createMaxShortEdge={createMaxShortEdge}
          setCreateMaxShortEdge={setCreateMaxShortEdge}
          createToken={createToken}
          setCreateToken={setCreateToken}
          createActivate={createActivate}
          setCreateActivate={setCreateActivate}
          createColabSession={createColabSession}
          setCreateColabSession={setCreateColabSession}
          createColabAccel={createColabAccel}
          setCreateColabAccel={setCreateColabAccel}
          createColabAuthMode={createColabAuthMode}
          setCreateColabAuthMode={setCreateColabAuthMode}
          createColabCliPath={createColabCliPath}
          setCreateColabCliPath={setCreateColabCliPath}
          createFizgigMode={createFizgigMode}
          setCreateFizgigMode={setCreateFizgigMode}
          createFizgigColabId={createFizgigColabId}
          setCreateFizgigColabId={setCreateFizgigColabId}
          createColabLocalPort={createColabLocalPort}
          setCreateColabLocalPort={setCreateColabLocalPort}
          onClose={() => setCreateOpen(false)}
          onSubmit={handleCreateSubmit}
        />
      )}

      {/* Runtime / CLI Log Modal */}
      {logModalServer && (
        <ServerLogModal
          server={logModalServer}
          onClose={() => setLogModalServerId(null)}
        />
      )}
    </div>
  );
};
