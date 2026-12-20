import React, { useCallback, useEffect, useRef, useState } from 'react';
import { apiClient } from '../services/apiClient';
import type {
  CaptionServerConfig,
  ColabAcceleratorOption,
  ColabServerConfig,
  ComfyServerConfig,
  FizgigServerConfig,
  ModalGpuOption,
  ModalServerConfig,
  ServerInstance,
  ServerKind,
} from '../types/flow';
import { MaterialIcon } from './MaterialIcon';

type ServerPatch = Partial<ServerInstance> & {
  token?: string;
  clearToken?: boolean;
  password?: string;
  clearPassword?: boolean;
  config?: Record<string, unknown>;
};

type ServerCreateInput = {
  kind: ServerKind;
  name: string;
  url: string;
  gpu?: string;
  modelName?: string;
  autoStopIdle?: boolean;
  token?: string;
  password?: string;
  activate?: boolean;
  config?: Record<string, unknown>;
};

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

const KIND_ORDER: ServerKind[] = ['fizgig', 'modal', 'colab', 'comfyui', 'caption'];

const KIND_META: Record<
  ServerKind,
  { kicker: string; title: string; subtitle: string; tabLabel: string }
> = {
  fizgig: {
    kicker: 'FIZGIG',
    title: 'Fizgig 训练',
    subtitle: '统一管理所有 Fizgig 训练实例（本机/SSH 如 myhost、Modal、Google Colab），独立于底层算力设置。',
    tabLabel: 'Fizgig 训练',
  },
  modal: {
    kicker: 'MODAL',
    title: 'Modal GPU',
    subtitle: '管理多个 Modal Launch 实例（不同目录、App 名、GPU 规格与自动释放策略）。',
    tabLabel: 'Modal GPU',
  },
  colab: {
    kicker: 'COLAB CLI',
    title: 'Google Colab',
    subtitle: '通过 google-colab-cli 连接远程 Colab 运行时，支持认证检测、算力申请、硬件探活与释放。',
    tabLabel: 'Colab 算力',
  },
  comfyui: {
    kicker: 'COMFYUI',
    title: 'ComfyUI 放大',
    subtitle: '管理多个 SeedVR2 放大实例，可分别设定短边上限、色彩校正与自定义工作流。',
    tabLabel: 'ComfyUI 放大',
  },
  caption: {
    kicker: 'CAPTION',
    title: '打标服务',
    subtitle: '每个实例可配置为内置 JoyCaption (llama-server) 或 OpenAI 兼容视觉大模型。',
    tabLabel: '打标服务',
  },
};

const STATUS_LABELS: Record<ServerInstance['status'], { label: string; color: string }> = {
  online: { label: '在线', color: '#34d399' },
  offline: { label: '离线', color: '#f28b82' },
  starting: { label: '启动中…', color: '#fdd663' },
  stopping: { label: '停止中…', color: '#fdd663' },
};

const FALLBACK_GPU_CATALOG: ModalGpuOption[] = [
  { id: 'L4', label: 'NVIDIA L4', vram_gb: 24, usable_gb: 22.56, usd_per_hour: 0.8 },
  { id: 'A10G', label: 'NVIDIA A10G', vram_gb: 24, usable_gb: 22.56, usd_per_hour: 1.1 },
  { id: 'L40S', label: 'NVIDIA L40S', vram_gb: 48, usable_gb: 45.12, usd_per_hour: 1.95 },
  { id: 'A100-40GB', label: 'NVIDIA A100 40GB', vram_gb: 40, usable_gb: 37.6, usd_per_hour: 2.1 },
  { id: 'A100-80GB', label: 'NVIDIA A100 80GB', vram_gb: 80, usable_gb: 75.2, usd_per_hour: 2.5 },
  { id: 'RTX-PRO-6000', label: 'NVIDIA RTX PRO 6000', vram_gb: 96, usable_gb: 90.24, usd_per_hour: 3.03 },
  { id: 'H100', label: 'NVIDIA H100 SXM5', vram_gb: 80, usable_gb: 75.2, usd_per_hour: 3.95 },
  { id: 'H200', label: 'NVIDIA H200 SXM', vram_gb: 141, usable_gb: 132.54, usd_per_hour: 4.54 },
  { id: 'B200', label: 'NVIDIA B200', vram_gb: 180, usable_gb: 169.2, usd_per_hour: 6.25 },
];

const FALLBACK_COLAB_CATALOG: ColabAcceleratorOption[] = [
  { id: 'T4', label: 'NVIDIA T4', kind: 'gpu', vram_gb: 16, cli_flag: '--gpu', cli_value: 'T4', tier_hint: 'Free / Pro', cu_per_hour: 1.17, cu_per_hour_high_mem: 1.27, cu_rate_note: '~1.07–1.27 CU/h' },
  { id: 'L4', label: 'NVIDIA L4', kind: 'gpu', vram_gb: 24, cli_flag: '--gpu', cli_value: 'L4', tier_hint: 'Pro', cu_per_hour: 1.71, cu_per_hour_high_mem: null, cu_rate_note: '~1.54–1.71 CU/h' },
  { id: 'G4', label: 'NVIDIA G4 (RTX PRO 6000)', kind: 'gpu', vram_gb: 96, cli_flag: '--gpu', cli_value: 'G4', tier_hint: 'Pro / Pro+', cu_per_hour: 6.71, cu_per_hour_high_mem: null, cu_rate_note: '~6.4–6.7 CU/h' },
  { id: 'A100', label: 'NVIDIA A100', kind: 'gpu', vram_gb: 40, cli_flag: '--gpu', cli_value: 'A100', tier_hint: 'Pro / Pro+', cu_per_hour: 5.4, cu_per_hour_high_mem: 6.77, cu_rate_note: '~5.3–7.5 CU/h' },
  { id: 'H100', label: 'NVIDIA H100', kind: 'gpu', vram_gb: 80, cli_flag: '--gpu', cli_value: 'H100', tier_hint: 'Pro+', cu_per_hour: 18.05, cu_per_hour_high_mem: null, cu_rate_note: '~18.05 CU/h' },
  { id: 'V5E1', label: 'TPU v5e-1', kind: 'tpu', vram_gb: 16, cli_flag: '--tpu', cli_value: 'V5E1', tier_hint: 'Pro / Pro+', cu_per_hour: 2.92, cu_per_hour_high_mem: null, cu_rate_note: '~2.92 CU/h' },
  { id: 'V6E1', label: 'TPU v6e-1', kind: 'tpu', vram_gb: 32, cli_flag: '--tpu', cli_value: 'V6E1', tier_hint: 'Pro+', cu_per_hour: 4.08, cu_per_hour_high_mem: null, cu_rate_note: '~4.08 CU/h' },
  { id: 'CPU', label: 'CPU Runtime', kind: 'cpu', vram_gb: null, cli_flag: '', cli_value: '', tier_hint: 'Free / Pro', cu_per_hour: 0.08, cu_per_hour_high_mem: 0.14, cu_rate_note: '免费层不扣费，付费/高内存 ~0.08–0.14 CU/h' },
];

function colabAccelDisplayValue(opt: ColabAcceleratorOption): string {
  return opt.vram_gb ? `${opt.id} (${opt.vram_gb}GB)` : opt.id;
}

function colabAccelOptionLabel(opt: ColabAcceleratorOption): string {
  const size = opt.vram_gb ? ` (${opt.vram_gb}GB)` : '';
  const rate =
    opt.cu_per_hour != null && opt.cu_per_hour > 0
      ? ` · ~${opt.cu_per_hour.toFixed(2)} CU/h`
      : '';
  return `${opt.id}${size}${rate} · ${opt.tier_hint}`;
}

function formatColabEstHours(balance?: number | null, rate?: number | null): string | null {
  if (balance == null || rate == null || !Number.isFinite(balance) || !Number.isFinite(rate) || rate <= 0) {
    return null;
  }
  if (balance <= 0) return '约 0.0h';
  return `约 ${(balance / rate).toFixed(1)}h`;
}

function formatMbToGb(mb?: number | null): string {
  if (mb == null || !Number.isFinite(mb) || mb <= 0) return '—';
  return `${(mb / 1024).toFixed(1)}GB`;
}

function gpuDisplayValue(opt: ModalGpuOption): string {
  return `${opt.id} (${opt.vram_gb}GB)`;
}

function gpuOptionLabel(opt: ModalGpuOption): string {
  return `${opt.id} (${opt.vram_gb}GB) · $${opt.usd_per_hour.toFixed(2)}/h`;
}

function shortGpuId(value?: string): string {
  const raw = String(value || '').trim();
  if (!raw) return 'L40S';
  return raw.split('(')[0].trim().split(/\s+/)[0] || 'L40S';
}

function defaultFizgigConfig(srv?: ServerInstance): FizgigServerConfig {
  const raw = (srv?.config || {}) as Partial<FizgigServerConfig>;
  const l = raw.launcher || ({} as FizgigServerConfig['launcher']);
  const cf = raw.colab_fizgig || ({} as NonNullable<FizgigServerConfig['colab_fizgig']>);
  const mode: 'ssh' | 'colab' =
    raw.launcher_mode === 'colab' || Boolean(cf.colab_server_id) ? 'colab' : 'ssh';
  return {
    launcher_mode: mode,
    launcher: {
      host: l.host || '',
      workdir: l.workdir || '',
      start_command: l.start_command || '',
      stop_command: l.stop_command || '',
      health_url: l.health_url || '',
      startup_timeout_seconds: l.startup_timeout_seconds || 600,
      stop_timeout_seconds: l.stop_timeout_seconds || 60,
    },
    colab_fizgig: {
      colab_server_id: cf.colab_server_id || '',
      local_port: cf.local_port ?? 18082,
      remote_port: cf.remote_port ?? 8081,
      drive_mount: cf.drive_mount ?? false,
      drive_cache_dir: cf.drive_cache_dir || '/content/drive/MyDrive/fizgig_cache',
      model_families: cf.model_families || 'moss_image,krea2',
      prefetch_models: Boolean(cf.prefetch_models),
      ssh_identity: cf.ssh_identity || '',
      auto_stop_after_train: cf.auto_stop_after_train ?? true,
      modal_project_dir: cf.modal_project_dir || '',
    },
  };
}

function fizgigDeployKind(srv: ServerInstance): 'colab' | 'modal' | 'ssh' {
  const cfg = defaultFizgigConfig(srv);
  if (cfg.launcher_mode === 'colab' || cfg.colab_fizgig?.colab_server_id) return 'colab';
  if (/\.modal\.run/i.test(srv.url || '') || /\.modal\.run/i.test(cfg.launcher.health_url || '')) {
    return 'modal';
  }
  return 'ssh';
}

function defaultModalConfig(srv?: ServerInstance): ModalServerConfig {
  const raw = (srv?.config || {}) as Partial<ModalServerConfig>;
  return {
    project_dir: raw.project_dir || '',
    app_file: raw.app_file || 'app.py',
    cli_path: raw.cli_path || '',
    app_name: raw.app_name || 'modal-fizgig',
    workspace_volume: raw.workspace_volume || 'modal-fizgig-workspace',
    profile: raw.profile || '',
    environment: raw.environment || '',
    gpu: raw.gpu || shortGpuId(srv?.gpu),
    auto_gpu: raw.auto_gpu ?? true,
    allowed_gpus:
      Array.isArray(raw.allowed_gpus) && raw.allowed_gpus.length > 0
        ? raw.allowed_gpus
        : ['L4', 'A10G', 'L40S', 'A100-40GB'],
    min_containers: raw.min_containers ?? 1,
    scaledown_seconds: raw.scaledown_seconds ?? 300,
    prefetch_models: Boolean(raw.prefetch_models),
    auto_proxy_token: raw.auto_proxy_token ?? true,
    auto_stop: raw.auto_stop ?? (srv?.autoStopIdle ?? true),
    stop_grace_seconds: raw.stop_grace_seconds ?? 90,
    startup_timeout_seconds: raw.startup_timeout_seconds ?? 1200,
  };
}

function defaultColabConfig(srv?: ServerInstance): ColabServerConfig {
  const raw = (srv?.config || {}) as Partial<ColabServerConfig>;
  return {
    cli_path: raw.cli_path || '',
    session_name: raw.session_name || 'latent-forge',
    accelerator: raw.accelerator || shortGpuId(srv?.gpu || 'T4'),
    high_mem: Boolean(raw.high_mem),
    auth_mode: raw.auth_mode === 'adc' ? 'adc' : 'oauth2',
    auto_stop: raw.auto_stop ?? (srv?.autoStopIdle ?? true),
    idle_timeout_minutes: raw.idle_timeout_minutes ?? 60,
    startup_timeout_seconds: raw.startup_timeout_seconds ?? 300,
    fizgig_enabled: Boolean(raw.fizgig_enabled),
    local_port: raw.local_port ?? 18082,
    remote_port: raw.remote_port ?? 8081,
    drive_mount: raw.drive_mount ?? false,
    drive_cache_dir: raw.drive_cache_dir || '/content/drive/MyDrive/fizgig_cache',
    model_families: raw.model_families || 'moss_image,krea2',
    prefetch_models: Boolean(raw.prefetch_models),
    ssh_identity: raw.ssh_identity || '',
    auto_stop_after_train: raw.auto_stop_after_train ?? true,
    modal_project_dir: raw.modal_project_dir || '',
  };
}

function defaultComfyConfig(srv?: ServerInstance): ComfyServerConfig {
  const raw = (srv?.config || {}) as Partial<ComfyServerConfig>;
  return {
    max_short_edge: raw.max_short_edge || 1280,
    max_resolution: raw.max_resolution || 2048,
    workflow: raw.workflow || '',
    color_correction: raw.color_correction || 'lab',
    offload_device: raw.offload_device || 'cuda:0',
    cache_model: raw.cache_model ?? true,
    encode_tiled: raw.encode_tiled ?? false,
    decode_tiled: raw.decode_tiled ?? true,
  };
}

function defaultCaptionConfig(srv?: ServerInstance): CaptionServerConfig {
  const raw = (srv?.config || {}) as Partial<CaptionServerConfig>;
  const local = raw.local || ({} as CaptionServerConfig['local']);
  const openai = raw.openai || ({} as CaptionServerConfig['openai']);
  return {
    backend: raw.backend === 'openai' ? 'openai' : 'local',
    local: {
      models_dir: local.models_dir || '',
      model_file: local.model_file || srv?.modelName || '',
      mmproj_file: local.mmproj_file || '',
      port: local.port || 8088,
      llama_server: local.llama_server || '',
    },
    openai: {
      base_url: openai.base_url || '',
      model: openai.model || '',
      max_tokens: openai.max_tokens || 512,
      timeout: openai.timeout || 180,
      temperature: openai.temperature ?? 0.6,
      top_p: openai.top_p ?? 0.9,
    },
  };
}

function instanceSummaryEndpoint(srv: ServerInstance): string {
  if (srv.kind === 'modal') {
    const cfg = defaultModalConfig(srv);
    return cfg.project_dir || srv.url || '未填写项目目录';
  }
  if (srv.kind === 'colab') {
    const cfg = defaultColabConfig(srv);
    return `session: ${cfg.session_name || '未设置'} · ${cfg.auth_mode.toUpperCase()}`;
  }
  if (srv.kind === 'caption') {
    const cfg = defaultCaptionConfig(srv);
    if (cfg.backend === 'openai') return cfg.openai.base_url || srv.url || 'OpenAI 兼容';
    return srv.url || `http://127.0.0.1:${cfg.local.port}/v1`;
  }
  return srv.url || '未填写地址';
}

function openableWebUrl(srv: ServerInstance): string | null {
  if (srv.status !== 'online') return null;
  if (srv.kind === 'colab') {
    if (srv.runtime?.fizgigReady && srv.runtime?.fizgigUrl) {
      return srv.runtime.fizgigUrl;
    }
    const raw = (srv.runtime?.sessionUrl || '').trim();
    return /^https:\/\//i.test(raw) ? raw : null;
  }
  if (srv.kind !== 'fizgig') return null;
  const raw = (srv.url || '').trim();
  if (!/^https?:\/\//i.test(raw)) return null;
  return raw;
}

const SERVERS_TAB_STORAGE_KEY = 'latent_forge_servers_tab_v1';
const VALID_SERVER_TABS = new Set<'all' | ServerKind>([
  'all',
  'fizgig',
  'modal',
  'colab',
  'comfyui',
  'caption',
]);

function readStoredServersTab(): 'all' | ServerKind {
  if (typeof window === 'undefined') return 'all';
  try {
    const raw = window.localStorage.getItem(SERVERS_TAB_STORAGE_KEY);
    if (raw && VALID_SERVER_TABS.has(raw as 'all' | ServerKind)) {
      return raw as 'all' | ServerKind;
    }
  } catch {
    // Ignore storage errors.
  }
  return 'all';
}

function colabSessionSummary(srv: ServerInstance): {
  hasActive: boolean;
  known: boolean;
  count: number;
  sessions: string[];
  rateHourly: number | null;
} {
  const sessions = srv.runtime?.activeSessions || [];
  const assignments = srv.runtime?.usageInfo?.activeAssignments;
  const rateHourly = srv.runtime?.usageInfo?.rateHourly ?? null;
  const count = Math.max(sessions.length, typeof assignments === 'number' ? assignments : 0);
  const hasActive = count > 0 || (rateHourly != null && rateHourly > 0);
  const known =
    hasActive ||
    srv.runtime?.authenticated === true ||
    typeof assignments === 'number';
  return { hasActive, known, count, sessions, rateHourly };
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
  const [activeTab, setActiveTabState] = useState<'all' | ServerKind>(() => readStoredServersTab());
  const setActiveTab = useCallback((next: 'all' | ServerKind) => {
    setActiveTabState(next);
    if (typeof window !== 'undefined') {
      try {
        window.localStorage.setItem(SERVERS_TAB_STORAGE_KEY, next);
      } catch {
        // Ignore storage errors.
      }
    }
  }, []);
  const [gpuCatalog, setGpuCatalog] = useState<ModalGpuOption[]>(FALLBACK_GPU_CATALOG);
  const [colabCatalog, setColabCatalog] = useState<ColabAcceleratorOption[]>(FALLBACK_COLAB_CATALOG);
  const [selectedByKind, setSelectedByKind] = useState<Partial<Record<ServerKind, string>>>({});
  const [busyId, setBusyId] = useState('');
  const [colabSessionBusy, setColabSessionBusy] = useState('');
  const [colabSessionError, setColabSessionError] = useState('');
  const [logModalServerId, setLogModalServerId] = useState<string | null>(null);
  const [logCopied, setLogCopied] = useState(false);
  const logPreRef = useRef<HTMLPreElement | null>(null);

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
    apiClient
      .getGpuCatalog()
      .then((list) => {
        if (Array.isArray(list) && list.length > 0) setGpuCatalog(list);
      })
      .catch(() => {});
    apiClient
      .getColabCatalog()
      .then((list) => {
        if (Array.isArray(list) && list.length > 0) setColabCatalog(list);
      })
      .catch(() => {});
  }, []);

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
  const logModalLines = logModalServer?.runtime?.logs || [];

  useEffect(() => {
    if (!logModalServerId || !logPreRef.current) return;
    const el = logPreRef.current;
    el.scrollTop = el.scrollHeight;
  }, [logModalServerId, logModalLines.length]);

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

  const gpuOptionsForSelect = (current?: string) => {
    const base = gpuCatalog.map((opt) => ({
      id: opt.id,
      value: gpuDisplayValue(opt),
      label: gpuOptionLabel(opt),
    }));
    const currentId = shortGpuId(current);
    if (current && !base.some((b) => b.value === current || b.id === currentId)) {
      return [{ id: currentId, value: current, label: current }, ...base];
    }
    return base;
  };

  const colabOptionsForSelect = (current?: string) => {
    const base = colabCatalog.map((opt) => ({
      id: opt.id,
      value: colabAccelDisplayValue(opt),
      label: colabAccelOptionLabel(opt),
    }));
    const currentId = shortGpuId(current).toUpperCase();
    if (current && !base.some((b) => b.value === current || b.id.toUpperCase() === currentId)) {
      return [{ id: currentId, value: current, label: current }, ...base];
    }
    return base;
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
                              <select
                                className="flow-select gpu-pill"
                                aria-label={`选择 ${srv.name} Colab 算力规格`}
                                disabled={srv.status === 'starting' || srv.status === 'stopping'}
                                value={srv.gpu || 'T4 (16GB)'}
                                onChange={(e) => onUpdate(srv.id, { gpu: e.target.value })}
                              >
                                {colabOptionsForSelect(srv.gpu).map((opt) => (
                                  <option key={opt.value} value={opt.value}>
                                    {opt.label}
                                  </option>
                                ))}
                              </select>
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
                              <select
                                className="flow-select gpu-pill"
                                aria-label={`选择 ${srv.name} GPU 规格`}
                                disabled={srv.status === 'starting' || srv.status === 'stopping'}
                                value={srv.gpu || 'L40S (48GB)'}
                                onChange={(e) => onUpdate(srv.id, { gpu: e.target.value })}
                              >
                                {gpuOptionsForSelect(srv.gpu).map((opt) => (
                                  <option key={opt.value} value={opt.value}>
                                    {opt.label}
                                  </option>
                                ))}
                              </select>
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
                  {selected.kind === 'fizgig' && (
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
                                    model_families: 'moss_image,krea2',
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
                                    <select
                                      className="flow-select form-field"
                                      aria-label="绑定 Colab 算力实例"
                                      value={cf.colab_server_id}
                                      onChange={(e) => updateCf({ colab_server_id: e.target.value })}
                                    >
                                      {colabServers.length === 0 ? (
                                        <option value="">（尚未添加 Colab 算力实例，请先到「Colab 算力」创建）</option>
                                      ) : (
                                        colabServers.map((cs) => (
                                          <option key={cs.id} value={cs.id}>
                                            {cs.name}（{cs.gpu || 'GPU'} · {cs.status === 'online' ? '在线' : '离线'}）
                                          </option>
                                        ))
                                      )}
                                    </select>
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
                                      placeholder="moss_image,krea2"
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
                  )}

                  {selected.kind === 'modal' && (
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
                            <select
                              className="flow-select form-field"
                              aria-label="配置 Modal 主选 GPU"
                              value={modalDraft.gpu}
                              onChange={(e) =>
                                setModalDraft((p) => ({ ...p, gpu: e.target.value }))
                              }
                            >
                              {gpuCatalog.map((opt) => (
                                <option key={opt.id} value={opt.id}>
                                  {gpuOptionLabel(opt)}
                                </option>
                              ))}
                            </select>
                          </label>
                          <label className="server-config-field">
                            <span>保活容器 (min_containers)</span>
                            <select
                              className="flow-select form-field"
                              aria-label="配置 Modal 保活容器"
                              value={modalDraft.min_containers}
                              onChange={(e) =>
                                setModalDraft((p) => ({
                                  ...p,
                                  min_containers: Number(e.target.value),
                                }))
                              }
                            >
                              <option value={1}>1 · 保持一个 GPU 容器</option>
                              <option value={0}>0 · 仅按请求启动</option>
                            </select>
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
                  )}

                  {selected.kind === 'colab' && (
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
                            <select
                              className="flow-select form-field"
                              aria-label="配置 Colab 认证模式"
                              value={colabDraft.auth_mode}
                              onChange={(e) =>
                                setColabDraft((p) => ({
                                  ...p,
                                  auth_mode: e.target.value === 'adc' ? 'adc' : 'oauth2',
                                }))
                              }
                            >
                              <option value="oauth2">oauth2（浏览器 OAuth 登录）</option>
                              <option value="adc">adc（gcloud Application Default Credentials）</option>
                            </select>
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
                            <select
                              className="flow-select form-field"
                              aria-label="配置 Colab 加速器规格"
                              value={colabDraft.accelerator}
                              onChange={(e) =>
                                setColabDraft((p) => ({ ...p, accelerator: e.target.value }))
                              }
                            >
                              {colabCatalog.map((opt) => (
                                <option key={opt.id} value={opt.id}>
                                  {colabAccelOptionLabel(opt)}
                                </option>
                              ))}
                            </select>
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
                          </div>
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
                                        border: '1px solid rgba(255,255,255,0.06)',
                                      }}
                                    >
                                      <span
                                        style={{
                                          fontFamily: 'var(--font-mono, monospace)',
                                          fontSize: 11.5,
                                          color: row.startsWith('[?]') ? '#fdd663' : 'rgba(255,255,255,0.85)',
                                          wordBreak: 'break-all',
                                        }}
                                      >
                                        {row}
                                      </span>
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
                                            setColabSessionError(err instanceof Error ? err.message : '终止会话失败');
                                          } finally {
                                            setColabSessionBusy('');
                                          }
                                        }}
                                      >
                                        {stoppingThis ? '终止中…' : '终止'}
                                      </button>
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
                  )}

                  {selected.kind === 'comfyui' && (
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
                            <select
                              className="flow-select form-field"
                              aria-label="配置 ComfyUI 色彩校正"
                              value={comfyDraft.color_correction}
                              onChange={(e) =>
                                setComfyDraft((p) => ({ ...p, color_correction: e.target.value }))
                              }
                            >
                              <option value="lab">lab（保色最稳）</option>
                              <option value="wavelet">wavelet</option>
                              <option value="adain">adain</option>
                              <option value="none">none（不校正）</option>
                            </select>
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
                            <select
                              className="flow-select form-field"
                              aria-label="配置 ComfyUI 显存卸载策略"
                              value={comfyDraft.offload_device || 'cuda:0'}
                              onChange={(e) => {
                                const val = e.target.value;
                                setComfyDraft((p) => ({
                                  ...p,
                                  offload_device: val,
                                  cache_model: val === 'none' ? false : p.cache_model ?? true,
                                }));
                              }}
                            >
                              <option value="cuda:0">cuda:0（常驻显存并缓存模型，最快，推荐 16GB+）</option>
                              <option value="cpu">cpu（卸载到内存并缓存，省显存但较慢）</option>
                              <option value="none">none（不卸载也不缓存，每次重载模型）</option>
                            </select>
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
                  )}

                  {selected.kind === 'caption' && (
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
        <div className="flow-modal-backdrop" onClick={() => setCreateOpen(false)}>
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
              <button type="button" className="mini-icon-btn" onClick={() => setCreateOpen(false)}>
                <MaterialIcon name="close" size={18} />
              </button>
            </div>

            <div className="server-config-grid">
              <label className="server-config-field">
                <span>服务类型</span>
                <select
                  className="flow-select form-field"
                  aria-label="新增实例服务类型"
                  value={createKind}
                  onChange={(e) => {
                    const k = e.target.value as ServerKind;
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
                >
                  {KIND_ORDER.map((k) => (
                    <option key={k} value={k}>
                      {KIND_META[k].title}
                    </option>
                  ))}
                </select>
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
                    <select
                      className="flow-select form-field"
                      aria-label="新增实例 GPU 规格"
                      value={createGpu}
                      onChange={(e) => setCreateGpu(e.target.value)}
                    >
                      {gpuCatalog.map((opt) => (
                        <option key={opt.id} value={gpuDisplayValue(opt)}>
                          {gpuOptionLabel(opt)}
                        </option>
                      ))}
                    </select>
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
                    <select
                      className="flow-select form-field"
                      aria-label="新增 Colab 加速器规格"
                      value={createColabAccel}
                      onChange={(e) => setCreateColabAccel(e.target.value)}
                    >
                      {colabCatalog.map((opt) => (
                        <option key={opt.id} value={opt.id}>
                          {colabAccelOptionLabel(opt)}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label className="server-config-field">
                    <span>认证模式</span>
                    <select
                      className="flow-select form-field"
                      aria-label="新增 Colab 认证模式"
                      value={createColabAuthMode}
                      onChange={(e) =>
                        setCreateColabAuthMode(e.target.value === 'adc' ? 'adc' : 'oauth2')
                      }
                    >
                      <option value="oauth2">oauth2（OAuth 浏览器登录）</option>
                      <option value="adc">adc（gcloud ADC）</option>
                    </select>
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
                    <select
                      className="flow-select form-field"
                      value={createFizgigMode}
                      onChange={(e) => {
                        const m = e.target.value === 'colab' ? 'colab' : 'ssh';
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
                    >
                      <option value="ssh">本机 / SSH / Modal（URL 指向 *.modal.run 自动关联 Modal）</option>
                      <option value="colab">Google Colab（Drive 缓存 + SSH 隧道 + HF 归档）</option>
                    </select>
                  </label>
                  {createFizgigMode === 'colab' ? (
                    <>
                      <label className="server-config-field">
                        <span>绑定 Colab 实例</span>
                        <select
                          className="flow-select form-field"
                          value={createFizgigColabId}
                          onChange={(e) => setCreateFizgigColabId(e.target.value)}
                        >
                          {servers.filter((s) => s.kind === 'colab').map((cs) => (
                            <option key={cs.id} value={cs.id}>
                              {cs.name}（{cs.gpu || 'GPU'}）
                            </option>
                          ))}
                        </select>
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
                    <select
                      className="flow-select form-field"
                      aria-label="新增打标后端类型"
                      value={createCaptionBackend}
                      onChange={(e) =>
                        setCreateCaptionBackend(e.target.value === 'openai' ? 'openai' : 'local')
                      }
                    >
                      <option value="local">内置 JoyCaption</option>
                      <option value="openai">OpenAI 兼容 LLM</option>
                    </select>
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
                  onClick={() => setCreateOpen(false)}
                >
                  取消
                </button>
                <button
                  type="button"
                  className="editor-primary-pill"
                  style={{ height: 34, padding: '0 16px', fontSize: 12.5 }}
                  onClick={handleCreateSubmit}
                >
                  保存并添加实例
                </button>
              </div>
            </div>
          </div>
        </div>
      )}

      {/* Runtime / CLI Log Modal */}
      {logModalServer && (
        <div
          className="flow-modal-backdrop"
          onClick={() => setLogModalServerId(null)}
        >
          <div
            className="flow-modal-card server-log-modal"
            role="dialog"
            aria-modal="true"
            aria-label={`${logModalServer.name} CLI 日志`}
            onClick={(e) => e.stopPropagation()}
          >
            <div className="server-log-modal-header">
              <div className="server-log-modal-title">
                <MaterialIcon name="terminal" size={18} style={{ color: '#a8c7fa', flexShrink: 0 }} />
                <h3>{logModalServer.name} · CLI 日志</h3>
                <span
                  className="forge-micro-badge"
                  style={{ color: STATUS_LABELS[logModalServer.status].color, flexShrink: 0 }}
                >
                  {STATUS_LABELS[logModalServer.status].label}
                </span>
              </div>
              <div className="server-log-modal-actions">
                <button
                  type="button"
                  className="server-config-btn"
                  disabled={logModalLines.length === 0}
                  onClick={() => {
                    const text = logModalLines.join('\n');
                    navigator.clipboard
                      ?.writeText(text)
                      .then(() => {
                        setLogCopied(true);
                        window.setTimeout(() => setLogCopied(false), 1600);
                      })
                      .catch(() => {});
                  }}
                >
                  <MaterialIcon name={logCopied ? 'check' : 'content_copy'} size={14} />
                  <span>{logCopied ? '已复制' : '复制'}</span>
                </button>
                <button
                  type="button"
                  className="mini-icon-btn"
                  onClick={() => setLogModalServerId(null)}
                  aria-label="关闭日志窗口"
                >
                  <MaterialIcon name="close" size={18} />
                </button>
              </div>
            </div>

            <div className="server-log-modal-meta">
              <span>阶段：{logModalServer.runtime?.phase || '—'}</span>
              {logModalServer.runtime?.detail && (
                <span
                  style={{
                    color: logModalServer.runtime?.error ? '#f28b82' : 'rgba(255,255,255,0.72)',
                  }}
                >
                  {logModalServer.runtime.detail}
                </span>
              )}
            </div>

            {logModalLines.length > 0 ? (
              <pre ref={logPreRef} className="modal-runtime-logs server-log-modal-pre">
                {logModalLines.join('\n')}
              </pre>
            ) : (
              <div className="server-log-modal-empty">暂无 CLI 日志输出</div>
            )}

            <div className="server-create-footer">
              <span style={{ fontSize: 11.5, color: 'rgba(255,255,255,0.5)' }}>
                共 {logModalLines.length} 行 · 实时同步（按 Esc 关闭）
              </span>
              <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                {logModalLines.length > 0 && (
                  <button
                    type="button"
                    className="server-config-btn"
                    onClick={() => {
                      if (logPreRef.current) {
                        logPreRef.current.scrollTop = logPreRef.current.scrollHeight;
                      }
                    }}
                  >
                    <MaterialIcon name="vertical_align_bottom" size={14} />
                    <span>滚动到底部</span>
                  </button>
                )}
                <button
                  type="button"
                  className="server-config-btn"
                  onClick={() => setLogModalServerId(null)}
                >
                  关闭
                </button>
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
