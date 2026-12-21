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
} from '../../types/flow';

export type ServerPatch = Partial<ServerInstance> & {
  token?: string;
  clearToken?: boolean;
  password?: string;
  clearPassword?: boolean;
  config?: Record<string, unknown>;
};

export type ServerCreateInput = {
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

export const KIND_ORDER: ServerKind[] = ['fizgig', 'modal', 'colab', 'comfyui', 'caption'];

export const KIND_META: Record<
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

export const STATUS_LABELS: Record<ServerInstance['status'], { label: string; color: string }> = {
  online: { label: '在线', color: '#34d399' },
  offline: { label: '离线', color: '#f28b82' },
  starting: { label: '启动中…', color: '#fdd663' },
  stopping: { label: '停止中…', color: '#fdd663' },
};

export const FALLBACK_GPU_CATALOG: ModalGpuOption[] = [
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

export const FALLBACK_COLAB_CATALOG: ColabAcceleratorOption[] = [
  { id: 'T4', label: 'NVIDIA T4', kind: 'gpu', vram_gb: 16, cli_flag: '--gpu', cli_value: 'T4', tier_hint: 'Free / Pro', cu_per_hour: 1.17, cu_per_hour_high_mem: 1.27, cu_rate_note: '~1.07–1.27 CU/h' },
  { id: 'L4', label: 'NVIDIA L4', kind: 'gpu', vram_gb: 24, cli_flag: '--gpu', cli_value: 'L4', tier_hint: 'Pro', cu_per_hour: 1.71, cu_per_hour_high_mem: null, cu_rate_note: '~1.54–1.71 CU/h' },
  { id: 'G4', label: 'NVIDIA G4 (RTX PRO 6000)', kind: 'gpu', vram_gb: 96, cli_flag: '--gpu', cli_value: 'G4', tier_hint: 'Pro / Pro+', cu_per_hour: 6.71, cu_per_hour_high_mem: null, cu_rate_note: '~6.4–6.7 CU/h' },
  { id: 'A100', label: 'NVIDIA A100', kind: 'gpu', vram_gb: 40, cli_flag: '--gpu', cli_value: 'A100', tier_hint: 'Pro / Pro+', cu_per_hour: 5.4, cu_per_hour_high_mem: 6.77, cu_rate_note: '~5.3–7.5 CU/h' },
  { id: 'H100', label: 'NVIDIA H100', kind: 'gpu', vram_gb: 80, cli_flag: '--gpu', cli_value: 'H100', tier_hint: 'Pro+', cu_per_hour: 18.05, cu_per_hour_high_mem: null, cu_rate_note: '~18.05 CU/h' },
  { id: 'V5E1', label: 'TPU v5e-1', kind: 'tpu', vram_gb: 16, cli_flag: '--tpu', cli_value: 'V5E1', tier_hint: 'Pro / Pro+', cu_per_hour: 2.92, cu_per_hour_high_mem: null, cu_rate_note: '~2.92 CU/h' },
  { id: 'V6E1', label: 'TPU v6e-1', kind: 'tpu', vram_gb: 32, cli_flag: '--tpu', cli_value: 'V6E1', tier_hint: 'Pro+', cu_per_hour: 4.08, cu_per_hour_high_mem: null, cu_rate_note: '~4.08 CU/h' },
  { id: 'CPU', label: 'CPU Runtime', kind: 'cpu', vram_gb: null, cli_flag: '', cli_value: '', tier_hint: 'Free / Pro', cu_per_hour: 0.08, cu_per_hour_high_mem: 0.14, cu_rate_note: '免费层不扣费，付费/高内存 ~0.08–0.14 CU/h' },
];

export function colabAccelDisplayValue(opt: ColabAcceleratorOption): string {
  return opt.vram_gb ? `${opt.id} (${opt.vram_gb}GB)` : opt.id;
}

export function colabAccelOptionLabel(opt: ColabAcceleratorOption): string {
  const size = opt.vram_gb ? ` (${opt.vram_gb}GB)` : '';
  const rate =
    opt.cu_per_hour != null && opt.cu_per_hour > 0
      ? ` · ~${opt.cu_per_hour.toFixed(2)} CU/h`
      : '';
  return `${opt.id}${size}${rate} · ${opt.tier_hint}`;
}

export function formatColabEstHours(balance?: number | null, rate?: number | null): string | null {
  if (balance == null || rate == null || !Number.isFinite(balance) || !Number.isFinite(rate) || rate <= 0) {
    return null;
  }
  if (balance <= 0) return '约 0.0h';
  return `约 ${(balance / rate).toFixed(1)}h`;
}

export function formatMbToGb(mb?: number | null): string {
  if (mb == null || !Number.isFinite(mb) || mb <= 0) return '—';
  return `${(mb / 1024).toFixed(1)}GB`;
}

export function gpuDisplayValue(opt: ModalGpuOption): string {
  return `${opt.id} (${opt.vram_gb}GB)`;
}

export function gpuOptionLabel(opt: ModalGpuOption): string {
  return `${opt.id} (${opt.vram_gb}GB) · $${opt.usd_per_hour.toFixed(2)}/h`;
}

export function shortGpuId(value?: string): string {
  const raw = String(value || '').trim();
  if (!raw) return 'L40S';
  return raw.split('(')[0].trim().split(/\s+/)[0] || 'L40S';
}

export function defaultFizgigConfig(srv?: ServerInstance): FizgigServerConfig {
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

export function fizgigDeployKind(srv: ServerInstance): 'colab' | 'modal' | 'ssh' {
  const cfg = defaultFizgigConfig(srv);
  if (cfg.launcher_mode === 'colab' || cfg.colab_fizgig?.colab_server_id) return 'colab';
  if (/\.modal\.run/i.test(srv.url || '') || /\.modal\.run/i.test(cfg.launcher.health_url || '')) {
    return 'modal';
  }
  return 'ssh';
}

export function defaultModalConfig(srv?: ServerInstance): ModalServerConfig {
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

export function defaultColabConfig(srv?: ServerInstance): ColabServerConfig {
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

export function defaultComfyConfig(srv?: ServerInstance): ComfyServerConfig {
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

export function defaultCaptionConfig(srv?: ServerInstance): CaptionServerConfig {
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

export function instanceSummaryEndpoint(srv: ServerInstance): string {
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

export function openableWebUrl(srv: ServerInstance): string | null {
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

export const SERVERS_TAB_STORAGE_KEY = 'latent_forge_servers_tab_v1';
export const VALID_SERVER_TABS = new Set<'all' | ServerKind>([
  'all',
  'fizgig',
  'modal',
  'colab',
  'comfyui',
  'caption',
]);

export function readStoredServersTab(): 'all' | ServerKind {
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

export function colabSessionSummary(srv: ServerInstance): {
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

export function gpuOptionsForSelect(gpuCatalog: ModalGpuOption[], current?: string) {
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
}

export function colabOptionsForSelect(colabCatalog: ColabAcceleratorOption[], current?: string) {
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
}
