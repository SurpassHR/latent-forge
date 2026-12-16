import type {
  AgentContext,
  AgentMcpCatalog,
  AgentModelCatalog,
  AgentAuthConfig,
  AgentAuthInput,
  AgentModelInfo,
  AgentMessage,
  AgentRuntimeModel,
  AgentSession,
  AgentSessionSummary,
  AgentStatus,
  AgentStreamEvent,
  BulkDeleteDatasetsResult,
  CaptionBackendInput,
  CaptionModelCatalog,
  CaptionModelsInput,
  CaptionBackendState,
  CaptionStatus,
  CaptionInstance,
  CaptionInstanceInput,
  CaptionInstances,
  CaptionTestResult,
  ComfyStatus,
  ComfyUIConfig,
  ComfyInstance,
  ComfyInstanceInput,
  CropStatus,
  CaptionMode,
  CropSaveResult,
  DatasetDetail,
  DatasetItem,
  DatasetSyncResult,
  DatasetSummary,
  FizgigConnectionInput,
  FizgigInstance,
  ModalInstance,
  ModalInstanceCheck,
  ModalInstanceInput,
  ModalInstances,
  FizgigInstanceInput,
  FizgigInstances,
  FizgigOutputRun,
  FizgigProcessConfig,
  FizgigProcessStatus,
  FizgigState,
  FizgigTrainInput,
  FizgigTrainResult,
  ImportResult,
  I2iCaptionResponse,
  I2iImportResult,
  I2iPairCaptionInput,
  JobEvent,
  JobSnapshot,
  JobSummary,
  MergeDatasetsResult,
  ModalRuntimeInput,
  ModalRuntimeStatus,
  ModelInfo,
  ModelProvider,
  ModelProviderInput,
  ModelProviderSettings,
  ModelSelection,
  NormalizeResponse,
  PackResponse,
  PresetResponse,
  RestartServerResult,
  SchemeResponse,
  RawImportResult,
  RawListing,
  ReviewItem,
  ReviewExportDirectoryResult,
  ReviewFolder,
  ReviewFolderMoveResult,
  ReviewFoldersState,
  ReviewSession,
  SamplePromptResult,
  SamplePromptsInput,
  StageStartResponse,
  TrainingApproveInput,
  TrainingContinueInput,
  TrainingEnqueueInput,
  TrainingQueueJob,
  TrainingQueueSummary,
  TrainingSample,
  UiSettings,
  UpscaleStatus,
  Workflow,
  WorkflowNode,
  WorkflowStartInput,
  WorkflowStatus,
  WorkflowStep,
  WorkflowStepKey,
  WorkflowStepStatus,
} from '../api/types';
import type { CreateJobInput, JobStream, JobStreamHandlers, StudioDataSource } from '../api/source';
import type { AgentStreamHandlers } from '../api/source';

const PALETTES = [
  ['#0b1220', '#1d3762', '#5ab6a6', '#f2c9a3'],
  ['#1a0f16', '#5b2844', '#d2788c', '#f5d3b3'],
  ['#0d1712', '#244d37', '#66b283', '#e8d3a4'],
  ['#17130c', '#4e3b1c', '#c99b58', '#f1e2bd'],
  ['#10131a', '#293652', '#718bb8', '#dce8e7'],
  ['#16120f', '#4a3024', '#b26d52', '#f3d2b4'],
];

function makeImage(index: number): string {
  const [bg, mid, accent, light] = PALETTES[index % PALETTES.length];
  const x = 180 + ((index * 97) % 420);
  const y = 140 + ((index * 61) % 260);
  const hair = 110 + ((index * 37) % 120);
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="1500" viewBox="0 0 1200 1500">
    <defs>
      <radialGradient id="g" cx="50%" cy="30%" r="80%"><stop stop-color="${mid}"/><stop offset="1" stop-color="${bg}"/></radialGradient>
      <linearGradient id="h" x1="0" y1="0" x2="1" y2="1"><stop stop-color="${light}" stop-opacity=".9"/><stop offset="1" stop-color="${accent}" stop-opacity=".35"/></linearGradient>
      <filter id="b"><feGaussianBlur stdDeviation="38"/></filter>
    </defs>
    <rect width="1200" height="1500" fill="url(#g)"/>
    <circle cx="${x}" cy="${y}" r="260" fill="${accent}" opacity=".15" filter="url(#b)"/>
    <path d="M ${x - 145} 620 Q ${x - 185} 320 ${x - 20} 230 Q ${x + 150} 260 ${x + 138} 470 Q ${x + 220} 520 ${x + 170} 690 L ${x + 78} 610 Q ${x + 30} 700 ${x - 30} 700 Q ${x - 110} 690 ${x - 145} 620Z" fill="url(#h)" opacity=".8"/>
    <path d="M ${x - 130} 760 Q ${x - 245} 1020 ${x - 330} 1500 L ${x + 390} 1500 Q ${x + 260} 980 ${x + 120} 750 Q ${x} 690 ${x - 130} 760Z" fill="${mid}" stroke="${light}" stroke-opacity=".28" stroke-width="4"/>
    <path d="M ${x + hair} 360 Q ${x + 310} 590 ${x + 160} 850" fill="none" stroke="${light}" stroke-width="35" opacity=".32"/>
    <rect x="70" y="70" width="1060" height="1360" fill="none" stroke="white" stroke-opacity=".08"/>
    <text x="82" y="118" fill="white" fill-opacity=".34" font-family="monospace" font-size="18">PREVIEW FRAME ${String(index + 1).padStart(3, '0')}</text>
    <text x="82" y="1408" fill="white" fill-opacity=".22" font-family="monospace" font-size="14">LOCAL FIXTURE · NO IMAGE UPLOAD</text>
  </svg>`;
  return `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`;
}

const CAPTIONS = [
  'A quiet portrait of a teal-haired character in a linen jacket, standing beside a rain-streaked window.',
  'A close study of pale expression and soft rim light, looking slightly away from the camera.',
  'Full body character reference against a neutral studio backdrop, relaxed posture and clean silhouette.',
  'A low-angle portrait with warm practical lights and a shallow depth of field.',
  'Character seated on concrete steps after school, late afternoon sun behind the shoulders.',
  'Profile portrait in cool ambient light with a cyan jacket and small silver accessories.',
  'A soft-focus half-body portrait against a muted green wall, direct and calm gaze.',
  'Character walking through a night street, reflections in the pavement and mint signage.',
];

function makeItems(count: number, start = 0, captioned = true): DatasetItem[] {
  return Array.from({ length: count }, (_, offset) => {
    const index = start + offset;
    const file = `${String(index).padStart(4, '0')}.jpg`;
    return {
      file,
      url: makeImage(index),
      caption: captioned || offset % 4 !== 0 ? CAPTIONS[index % CAPTIONS.length] : '',
      captioned: captioned || offset % 4 !== 0,
      tags: ['1girl', 'solo', 'character', index % 2 ? 'portrait' : 'full_body'],
      src: `fixture_${index}.jpg`,
      size: [1200, 1500],
    };
  });
}

function makeReviewItems(count: number): ReviewItem[] {
  return Array.from({ length: count }, (_, index) => ({
    file: `preview_${String(index + 1).padStart(3, '0')}.jpg`,
    url: makeImage(index + 2),
    media: 'image',
    source: ['danbooru', 'bing', 'google'][index % 3],
    width: 1200,
    height: 1500,
    cropped: false,
    src_size: null,
    rating: index % 7 === 0 ? 's' : 'g',
    tags: ['1girl', 'solo', index % 2 ? 'looking_at_viewer' : 'profile', index % 3 ? 'outdoors' : 'indoors'],
  }));
}

function nowSeconds() {
  return Date.now() / 1000;
}

const WORKFLOW_STEPS: Array<[WorkflowStepKey, string]> = [
  ['collect', '采集'], ['review', '人工审核'], ['dataset', '数据准备'],
  ['modal', 'Modal / Fizgig'], ['test_train', '测试训练'],
  ['test_approval', '人工确认'], ['formal_train', '正式训练'],
  ['artifacts', '产物归档'], ['release', '资源释放'],
];

function wfStep(key: WorkflowStepKey, label: string, status: WorkflowStepStatus,
  detail: string, action = ''): WorkflowStep {
  return { key, label, status, detail, action, started: null, ended: null };
}

function makeWorkflow(
  id: string, name: string, status: WorkflowStatus,
  state: Partial<Record<WorkflowStepKey, [WorkflowStepStatus, string, string?]>>,
  created: number, artifacts: Workflow['artifacts'] = [], error = '',
  queue: Workflow['queue'] = {},
): Workflow {
  const steps = WORKFLOW_STEPS.map(([key, label]) => {
    const [stepStatus = 'pending', detail = '', action = ''] = state[key] || [];
    return wfStep(key, label, stepStatus, detail, action);
  });
  const current = steps.find((step) => !['done', 'skipped'].includes(step.status));
  return {
    id, name, mode: 'existing', status, current_step: current?.key || 'done',
    steps,
    config: { family: 'krea2', formal_epochs: 12, formal_megapixels: '1.0' },
    created, updated: created + 300, error, queue, artifacts, events: [],
    links: {
      project: `#/preview/project/${encodeURIComponent(name)}/curate`,
      review: `#/preview/project/${encodeURIComponent(name)}/curate`,
      train: `#/preview/project/${encodeURIComponent(name)}/train`,
      queue: '#/preview/train', workflow: `#/preview/workflows/${id}`,
    },
  };
}

function makeNodeWorkflow(
  id: string, name: string, status: WorkflowStatus, created: number,
): Workflow {
  const nodes: WorkflowNode[] = [
    {
      id: 'n_inspect', key: 'inspect', role: 'inspect', title: '检查现状',
      kind: 'agent', status: 'done', depends_on: [], gate: '', gate_approved: '',
      input: {}, output: [], result: { summary: '已确认 18 张图与 caption 状态' },
      error: '', detail: '已确认 18 张图与 caption 状态', attempts: 1,
      agent: { status: 'done', started: created, ended: created + 12 },
      policy: {}, agent_messages: [],
    },
    {
      id: 'n_collect', key: 'collect', role: 'collect', title: '采集与审核',
      kind: 'agent', status: 'done', depends_on: ['inspect'], gate: 'review',
      gate_approved: 'review', input: {}, output: [],
      result: { summary: '审核通过 · 18 张候选' }, error: '',
      detail: '审核通过 · 18 张候选', attempts: 2,
      agent: { status: 'done', started: created + 20, ended: created + 89 },
      policy: {}, agent_messages: [],
    },
    {
      id: 'n_caption', key: 'caption', role: 'caption', title: '打标',
      kind: 'agent', status: 'done', depends_on: ['collect'], gate: '',
      gate_approved: '', input: {}, output: [], result: { summary: 'caption 18/18' },
      error: '', detail: 'caption 18/18', attempts: 1,
      agent: { status: 'done', started: created + 100, ended: created + 146 },
      policy: {}, agent_messages: [],
    },
    {
      id: 'n_build', key: 'build', role: 'build', title: '组装数据集',
      kind: 'agent', status: 'running', depends_on: ['caption'], gate: '',
      gate_approved: '', input: {}, output: [], result: {},
      error: '', detail: '正在生成 kohya 目录与训练配置', attempts: 1,
      agent: { status: 'running', started: created + 160, ended: null },
      policy: {}, agent_messages: [
        { ts: created + 170, role: 'thinking', text: '检查 _hr 与 caption 配对。' },
        { ts: created + 172, role: 'tool', tool: 'ldp_build', status: 'in_progress' },
      ],
    },
    {
      id: 'n_verify', key: 'verify', role: 'verify', title: '视觉验证',
      kind: 'agent', status: 'done', depends_on: ['caption'], gate: '',
      gate_approved: '', input: {}, output: [], result: { summary: '联系表检查通过' },
      error: '', detail: '联系表检查通过', attempts: 1,
      agent: { status: 'done', started: created + 160, ended: created + 201 },
      policy: {}, agent_messages: [],
    },
    {
      id: 'n_archive', key: 'archive', role: 'verify', title: '归档产物',
      kind: 'agent', status: 'pending', depends_on: ['build', 'verify'], gate: '',
      gate_approved: '', input: {}, output: [], result: {},
      error: '', detail: '等待组装与视觉验证完成', attempts: 0,
      agent: { status: 'idle', started: null, ended: null },
      policy: {}, agent_messages: [],
    },
  ];
  const steps: WorkflowStep[] = nodes.map((node) => ({
    key: node.key, label: node.title, status: node.status === 'canceled'
      ? 'failed' : node.status as WorkflowStep['status'],
    detail: node.detail || '', action: node.gate || '',
  }));
  return {
    id, name, goal: '准备并组装一版可训练的数据集',
    mode: 'existing', status, current_step: 'build', current_nodes: ['build'],
    nodes, steps,
    config: { family: 'krea2', formal_epochs: 12, formal_megapixels: '1.0' },
    created, updated: created + 202, error: '', queue: {}, artifacts: [], events: [],
    links: {
      workflow: `#/preview/workflows/${id}`,
      project: `#/preview/project/${encodeURIComponent(name)}/curate`,
    },
  };
}

const PREVIEW_PROVIDERS: ModelProvider[] = [
  {
    id: 'studio_local', name: 'Local Vision', base_url: 'http://127.0.0.1:1234/v1',
    wire_api: 'chat-completions',
    source: 'studio', editable: true, has_token: true,
    auth_kind: 'studio', manual_models: ['local/manual-model'], allow_unverified: true,
    compatible: true,
  },
];

const PREVIEW_MODELS: Record<string, ModelInfo[]> = {
  studio_local: [
    {
      id: 'local/vision-agent', display_name: 'Local Vision Agent', provider_id: 'studio_local',
      source: 'discovered', available: true, verification: 'valid',
      description: 'Preview vision model', supports_images: true,
      input_modalities: ['text', 'image/png'], recommended_api: 'chat-completions',
      api_endpoints: { 'chat-completions': 'http://127.0.0.1:1234/v1' },
    },
    {
      id: 'local/manual-model', display_name: 'Local Manual Model', provider_id: 'studio_local',
      source: 'manual', available: true, verification: 'unverified',
      description: '手工添加，未通过 Provider 模型发现验证', supports_images: null,
    },
    {
      id: 'local/text-only', display_name: 'Text Only', provider_id: 'studio_local',
      source: 'discovered', available: true, verification: 'valid',
      description: 'Text-only model', supports_images: false,
      input_modalities: ['text'], recommended_api: 'chat-completions',
      api_endpoints: { 'chat-completions': 'http://127.0.0.1:1234/v1' },
    },
  ],
};

class PreviewDataSource implements StudioDataSource {
  readonly mode = 'preview' as const;
  private settings: UiSettings = {
    sources: ['danbooru', 'bing'],
    sourceTags: { danbooru: 'hatsune_miku rating:general', bing: 'anime portrait cinematic' },
    limit: 18,
    ratings: 'g',
    mode: 'long',
    trigger: 'miku_stage',
    scheme: 'anime_character',
    name: 'miku_stage_02',
    topupCount: 6,
    upscale: true,
    comfyuiUrl: 'http://127.0.0.1:8188',
  };
  private itemsByProject: Record<string, DatasetItem[]> = {
    miku_stage_02: makeItems(18, 0, false).map((item) => ({ ...item, caption: '', captioned: false })),
    ayaka_portrait: makeItems(12, 18, false),
    moonlit_anime: makeItems(24, 30, true),
    chibi_sprite_sheet: makeItems(16, 54, true),
    kaede_v3: makeItems(9, 70, false),
  };
  private reviewItems = makeReviewItems(12);
  private rejectedItems = new Map<string, ReviewItem>();
  private review: ReviewSession = {
    job_id: 'preview-review',
    status: 'review',
    round: 0,
    can_refetch: true,
    items: this.reviewItems,
    crop_done: false,
    preset: 'sdxl',
    upscale: true,
    rejected: [],
  };
  private jobs: JobSummary[] = [
    {
      id: 'preview-review',
      name: 'miku_stage_02',
      status: 'review',
      stage: 'fetch',
      progress: 0.3,
      kind: 'pipeline',
      crop_done: false,
      cfg: {
        name: 'miku_stage_02', sources: [{ name: 'danbooru', tags: 'hatsune_miku' }],
        limit: 18, ratings: 'g', min_size: 512, mode: 'long', trigger: 'miku_stage', safe: 'strict', preset: '', upscale: true,
      },
    },
  ];
  private recentEvents = new Map<string, JobEvent[]>();
  private builtProjects = new Set(['ayaka_portrait', 'moonlit_anime', 'chibi_sprite_sheet']);
  private projectOrder = ['miku_stage_02', 'ayaka_portrait', 'moonlit_anime', 'chibi_sprite_sheet', 'kaede_v3'];
  private triggerOverrides = new Map<string, string>();
  private schemeOverrides = new Map<string, string>();
  private seriesOverrides = new Map<string, string>();
  private defaultSeries: Record<string, string> = {
    miku_stage_02: 'Character',
    ayaka_portrait: 'Character',
    moonlit_anime: 'Anime',
    chibi_sprite_sheet: 'Anime',
  };
  private rawCrops = new Map<string, { width: number; height: number; src_size: [number, number]; cropV: number }>();
  private rawRejected = new Map<string, DatasetItem[]>();
  private reviewFolders = new Map<string, ReviewFoldersState>();
  private reviewFolderSeq = 0;
  private agentSessions = new Map<string, AgentSession>([[`preview-agent-saved`, {
    id: 'preview-agent-saved',
    title: '检查工作区状态',
    created: nowSeconds() - 3600,
    updated: nowSeconds() - 240,
    status: 'idle',
    context: { route: '/agent', stage: 'agent' },
    runtime_model: { provider_id: 'deepseek', model_id: 'deepseek-v4-pro', model_name: 'DeepSeek V4 Pro' },
    context_available: true,
    messages: [
      { id: 'preview-agent-user', role: 'user', text: '检查这个项目下一步该做什么', ts: nowSeconds() - 300 },
      { id: 'preview-agent-assistant', role: 'assistant', text: '当前有 1 个项目待审核，建议先处理审核批次。', ts: nowSeconds() - 240 },
    ],
  }]]);
  private agentModelSelection: AgentRuntimeModel | null = null;
  private agentModels: AgentModelInfo[] = [
    {
      provider_id: 'deepseek', model_id: 'deepseek-v4-pro', model_name: 'DeepSeek V4 Pro',
      reasoning: true, input: ['text'], context_window: 1_000_000, max_tokens: 384_000,
    },
    {
      provider_id: 'deepseek', model_id: 'deepseek-flash', model_name: 'DeepSeek V4.1 Flash',
      reasoning: true, input: ['text', 'image'], context_window: 1_000_000, max_tokens: 384_000,
    },
  ];
  private agentAuth = new Map<string, 'api_key' | 'oauth'>([
    ['opencode-go', 'api_key'],
    ['deepseek', 'api_key'],
  ]);
  private agentCustom = new Map<string, { base_url: string; keyless: boolean }>();
  private agentSubscribers = new Map<string, Set<(event: AgentStreamEvent) => void>>();
  private agentTimers = new Map<string, number[]>();
  private fizgig: FizgigState = {
    connected: true,
    detail: 'Fizgig 已连接 · NVIDIA L4',
    url: 'https://demo--modal-fizgig-fizgigui-ui.us-east.modal.run',
    has_proxy_token: true,
    family: 'krea2',
    preset: 'Krea 2 · 1024',
    epochs: 12,
    megapixels: '0.25',
    lora_name: 'miku_stage_02',
    sample_prompt: 'miku_stage, a portrait in soft light',
    sample_prompts: [
      'miku_stage, a portrait in soft light',
      'miku_stage, full body on a rooftop at dusk',
      'miku_stage, close-up, laughing in the rain',
    ],
    stats: { device_name: 'NVIDIA L4 · 24 GB', vram: [8.4, 24], ram: [18, 64] },
    schema: {
      order: ['krea2', 'sdxl'],
      families: [
        {
          key: 'krea2', display_name: 'Krea 2', gui_label: 'Krea 2', media: ['photo'],
          presets: [{ name: 'Krea 2 · 1024', values: { DATASET_MEGAPIXELS: '0.25', NETWORK_DIM: '8' } }],
        },
        {
          key: 'sdxl', display_name: 'SDXL', gui_label: 'SDXL', media: ['photo'],
          presets: [{ name: 'SDXL · 1024', values: { DATASET_MEGAPIXELS: '0.5', NETWORK_DIM: '8' } }],
        },
      ],
    },
    run: { state: 'idle', stage: '', progress: null, running: false },
    datasets: { root: '/mnt/fizgig/datasets', datasets: [], total: 0 },
    outputs: {
      folders: ['/mnt/fizgig/output_loras'],
      runs: [{
        name: 'miku_stage_02', folder: '/mnt/fizgig/output_loras', samples: 12, time: nowSeconds() - 3600,
        files: [{
          name: 'miku_stage_02.safetensors', path: '/mnt/fizgig/output_loras/miku_stage_02.safetensors',
          size: 48_000_000, epoch: null, kind: 'lora',
          download: 'data:text/plain,preview-lora',
        }],
      }],
    },
  };
  private modalRuntime: ModalRuntimeStatus = {
    phase: 'ready',
    detail: 'Fizgig 已就绪 · NVIDIA L4',
    error: '',
    owned: true,
    logs: ['部署 modal-fizgig · GPU L4->A10G', 'Fizgig endpoint: demo modal.run', 'Fizgig 已就绪'],
    project_dir: '/Users/demo/Projects/modal-fizgig',
    app_file: 'app.py',
    cli_path: '',
    app_file_resolved: '/Users/demo/Projects/modal-fizgig/app.py',
    cli_resolved: '/Users/demo/Projects/modal-fizgig/.venv/bin/modal',
    cli_found: true,
    project_exists: true,
    app_file_exists: true,
    configured: true,
    app_name: 'modal-fizgig',
    profile: '',
    environment: '',
    gpu: 'L4->A10G',
    min_containers: 1,
    scaledown_seconds: 3600,
    prefetch_models: false,
    auto_proxy_token: true,
    auto_stop: true,
    stop_grace_seconds: 90,
    startup_timeout_seconds: 1200,
    auto_stopped: false,
    auto_stop_wait: null,
    fizgig_url: 'https://demo--modal-fizgig-fizgigui-ui.us-east.modal.run',
    has_proxy_token: true,
    started_at: nowSeconds() - 3600,
    ready_at: nowSeconds() - 3300,
    stopped_at: null,
    queue: { jobs: 1, busy: false, pending_approval: 1, queued: 0 },
  };
  private fizgigProcess: FizgigProcessStatus = {
    host: '',
    workdir: '/opt/fizgig',
    start_command: 'bash /opt/aigate/20_start_fizgig.sh',
    stop_command: "pkill -f 'bootstrap.py serve'",
    health_url: 'http://127.0.0.1:18081',
    startup_timeout_seconds: 600,
    stop_timeout_seconds: 60,
    phase: 'ready',
    detail: 'Fizgig 进程已就绪（预览）',
    error: '',
    logs: ['启动: bash /opt/aigate/20_start_fizgig.sh', 'Fizgig 已响应'],
    pid: 4242,
    started_at: nowSeconds() - 3600,
    ready_at: nowSeconds() - 3300,
    stopped_at: null,
  };
  private captionBackend: CaptionBackendState = {
    backend: 'local',
    local: {
      models_dir: '/Users/demo/models',
      model_file: '',
      mmproj_file: '',
      port: 8765,
      llama_server: '',
    },
    openai: {
      base_url: '',
      model: '',
      provider_id: '',
      has_api_key: false,
      max_tokens: 512,
      timeout: 180,
      temperature: 0.6,
      top_p: 0.9,
    },
    status: {
      backend: 'local',
      url: 'http://127.0.0.1:8765/v1',
      running: true,
      started_by_us: true,
      reachable: true,
      detail: 'joycaption-preview',
      port: 8765,
      models_dir: '/Users/demo/models',
      models: ['joycaption-q4.gguf', 'mmproj.gguf'],
      llama_server: '/opt/homebrew/bin/llama-server',
      refcount: 0,
      manual: true,
      openai: {
        base_url: '',
        model: '',
        provider_id: '',
        has_api_key: false,
        max_tokens: 512,
        timeout: 180,
        temperature: 0.6,
        top_p: 0.9,
      },
    },
  };
  private workflows: Workflow[] = [
    makeWorkflow('wf_miku_test', 'miku_stage_02', 'waiting_test_approval', {
      collect: ['skipped', '使用已有数据集'],
      review: ['skipped', '已审核'],
      dataset: ['done', '18 张 · caption 18/18'],
      modal: ['done', 'Fizgig 已就绪 · NVIDIA L4'],
      test_train: ['done', '低分辨率测试完成'],
      test_approval: ['waiting', '查看测试样例并确认正式训练', 'test_approval'],
    }, nowSeconds() - 2400, [], '', { test: 'tq_miku_test' }),
    makeWorkflow('wf_moonlit_review', 'moonlit_anime', 'waiting_review', {
      collect: ['done', '采集完成 · 24 张候选'],
      review: ['waiting', '等待人工审核、裁剪与确认', 'review'],
    }, nowSeconds() - 420),
    makeWorkflow('wf_ayaka_done', 'ayaka_portrait', 'completed', {
      collect: ['skipped', '使用已有数据集'],
      review: ['skipped', '已审核'],
      dataset: ['done', '12 张 · caption 12/12'],
      modal: ['done', 'Fizgig 已就绪'],
      test_train: ['done', '测试完成'],
      test_approval: ['done', '测试已通过'],
      formal_train: ['done', '正式训练完成'],
      artifacts: ['done', '已拉回 2 个文件'],
      release: ['done', 'Modal 已停止，GPU 已释放'],
    }, nowSeconds() - 7200, [
      { name: 'ayaka_portrait.safetensors', path: 'train_outputs/wf_ayaka_done/ayaka_portrait.safetensors',
        size: 48_000_000, url: makeImage(9) },
    ]),
    makeWorkflow('wf_kaede_error', 'kaede_v3', 'failed', {
      collect: ['skipped', '使用已有数据集'],
      review: ['skipped', '已审核'],
      dataset: ['failed', 'caption 仍缺 2 张', 'retry'],
    }, nowSeconds() - 1200, [], 'caption 仍缺 2 张'),
    makeNodeWorkflow('wf_preview_dag', 'moonlit_dag', 'running', nowSeconds() - 360),
  ];
  private modelProviders: ModelProvider[] = structuredClone(PREVIEW_PROVIDERS);
  private modelSelection: ModelSelection = {
    provider_id: 'studio_local', model_id: 'local/vision-agent',
  };
  private trainingQueue: TrainingQueueJob[] = [
    {
      id: 'tq_miku_test', name: 'miku_stage_02', strategy: 'test', status: 'waiting_approval',
      family: 'krea2', target_lora: 'miku_stage_02', lora_name: 'miku_stage_02_test',
      epochs: 2, megapixels: '0.25', formal_epochs: 12, formal_megapixels: '1.0',
      preset: 'Krea 2 · 1024', sample_prompt: 'miku_stage, portrait, soft light',
      sample_prompts: ['miku_stage, portrait, soft light', 'miku_stage, close up'],
      force: false, created: nowSeconds() - 900, started: nowSeconds() - 840, ended: nowSeconds() - 360,
      error: '', warnings: [], problems: [], progress: { epoch: 2, total_epochs: 2, percent: 100, speed: '5.1 s/it' },
      run: { state: 'completed', lora: 'miku_stage_02_test', history_id: 'fr_miku_test',
        started_at: nowSeconds() - 840, training_at: nowSeconds() - 810, ended_at: nowSeconds() - 360 },
      samples: [
        { name: 'miku_stage_02_test_e000001_01.jpg', path: '/out/sample/test-01.jpg', epoch: 1, time: nowSeconds() - 500, prompt: 'miku_stage, portrait' },
        { name: 'miku_stage_02_test_e000002_01.jpg', path: '/out/sample/test-02.jpg', epoch: 2, time: nowSeconds() - 380, prompt: 'miku_stage, portrait' },
        { name: 'miku_stage_02_test_e000002_02.jpg', path: '/out/sample/test-03.jpg', epoch: 2, time: nowSeconds() - 370, prompt: 'miku_stage, close up' },
      ],
    },
    {
      id: 'tq_moonlit_formal', name: 'moonlit_anime', strategy: 'formal', status: 'running',
      family: 'krea2', target_lora: 'moonlit_anime', lora_name: 'moonlit_anime',
      epochs: 12, megapixels: '1.0', formal_epochs: 12, formal_megapixels: '1.0',
      preset: 'Krea 2 · 1024', sample_prompt: 'moonlit, anime key visual',
      sample_prompts: ['moonlit, anime key visual', 'moonlit, cinematic wide shot'],
      force: false, created: nowSeconds() - 1600, started: nowSeconds() - 1500, ended: null,
      error: '', warnings: [], problems: [],
      progress: { epoch: 3, total_epochs: 12, step: 240, total_steps: 960, percent: 25, eta: '2h 40m', loss: '0.47', speed: '2.4 s/it' },
      run: { state: 'running', lora: 'moonlit_anime', history_id: 'fr_moonlit',
        started_at: nowSeconds() - 1500, training_at: nowSeconds() - 1470, ended_at: null }, samples: [],
    },
    {
      id: 'tq_ayaka_test', name: 'ayaka_portrait', strategy: 'test', status: 'queued',
      family: 'sdxl', target_lora: 'ayaka_portrait', lora_name: 'ayaka_portrait_test',
      epochs: 2, megapixels: '0.25', formal_epochs: 12, formal_megapixels: '1.0',
      preset: 'SDXL · 1024', sample_prompt: 'ayaka, portrait',
      sample_prompts: ['ayaka, portrait', 'ayaka, full body in a garden'],
      force: false, created: nowSeconds() - 120, started: null, ended: null,
      error: '', warnings: [], problems: [], progress: null, run: { state: 'idle' }, samples: [],
    },
    {
      id: 'tq_chibi_done', name: 'chibi_sprite_sheet', strategy: 'formal', status: 'completed',
      family: 'krea2', target_lora: 'chibi_sprite_sheet', lora_name: 'chibi_sprite_sheet',
      epochs: 8, megapixels: '1.0', formal_epochs: 8, formal_megapixels: '1.0',
      preset: 'Krea 2 · 1024', sample_prompt: 'chibi, sprite sheet, soft light',
      force: false, created: nowSeconds() - 7200, started: nowSeconds() - 6800, ended: nowSeconds() - 3600,
      error: '', warnings: [], problems: [],
      progress: { epoch: 8, total_epochs: 8, step: 120, total_steps: 120, percent: 100, speed: '3.2 s/it' },
      run: { state: 'completed', lora: 'chibi_sprite_sheet', output_dir: '/out', history_id: 'fr_chibi',
        started_at: nowSeconds() - 6800, training_at: nowSeconds() - 6750, ended_at: nowSeconds() - 3600 },
      samples: [], artifacts: [],
    },
  ];

  private summary(name: string): DatasetSummary {
    const items = this.itemsByProject[name] ?? [];
    const defaultTrigger = name === 'miku_stage_02' ? 'miku_stage'
      : name === 'kaede_v3' ? 'kaede'
        : name === 'ayaka_portrait' ? 'ayaka'
          : name === 'moonlit_anime' ? 'moonlit' : 'chibi';
    const trigger = this.triggerOverrides.get(name) ?? defaultTrigger;
    const scheme = this.schemeOverrides.get(name)
      ?? (name === 'moonlit_anime' ? 'style' : 'anime_character');
    const series = this.seriesOverrides.has(name)
      ? this.seriesOverrides.get(name) || ''
      : this.defaultSeries[name] || '';
    const liveJob = this.jobs.find((job) => job.name === name
      && ['queued', 'running', 'review'].includes(job.status));
    if (liveJob) {
      return {
        name, images: items.length, captioned: items.filter((item) => item.captioned).length,
        trigger, scheme, series, cover: items[0]?.url || '',
        built: this.builtProjects.has(name), has_raw: true, mtime: nowSeconds() - 180,
        live: true, kind: liveJob.kind, stage: liveJob.stage,
        stage_status: liveJob.status === 'review' ? 'review' : 'running',
        progress: liveJob.progress, parked: Boolean(liveJob.parked),
        hr_src: 0, hr: 0, crop_done: false, reviewed: false,
      };
    }
    if (name === 'kaede_v3') {
      return {
        name, images: 9, captioned: 0, trigger, scheme, series, cover: items[0]?.url || '',
        built: false, has_raw: true, mtime: nowSeconds() - 86400 * 3, orphan: true, note: '已放弃',
        hr_src: 0, hr: 0, crop_done: false, reviewed: false,
      };
    }
    const captioned = items.filter((item) => item.captioned).length;
    return {
      name, images: items.length, captioned, trigger, scheme, series,
      cover: items[0]?.url || '', built: this.builtProjects.has(name), has_raw: true,
      mtime: nowSeconds() - ({ ayaka_portrait: 3600, moonlit_anime: 86400 * 2, chibi_sprite_sheet: 86400 * 8 }[name] ?? 0),
      hr_src: items.length, hr: items.length, crop_done: true, reviewed: true,
    };
  }

  async listDatasets() {
    return this.projectOrder
      .map((name) => this.summary(name));
  }

  async updateDatasetConfig(name: string, input: { name?: string; trigger?: string; scheme?: string; series?: string }) {
    const old = name;
    const oldSummary = this.summary(old);
    const next = (input.name ?? old).trim();
    if (!next) throw new Error('数据集名不能为空');
    if (next !== old) {
      if (this.itemsByProject[next]) throw new Error(`名称「${next}」已被占用`);
      this.itemsByProject[next] = this.itemsByProject[old] || [];
      delete this.itemsByProject[old];
      if (this.builtProjects.delete(old)) this.builtProjects.add(next);
      this.projectOrder = this.projectOrder.map((item) => item === old ? next : item);
      this.jobs = this.jobs.map((job) => job.name === old ? { ...job, name: next } : job);
      this.trainingQueue = this.trainingQueue.map((job) => job.name === old ? { ...job, name: next } : job);
      this.workflows = this.workflows.map((flow) => flow.name === old ? { ...flow, name: next } : flow);
      const folders = this.reviewFolders.get(old);
      if (folders) {
        this.reviewFolders.set(next, { ...folders, dataset: next });
        this.reviewFolders.delete(old);
      }
      if (this.triggerOverrides.has(old)) {
        this.triggerOverrides.set(next, this.triggerOverrides.get(old) || '');
        this.triggerOverrides.delete(old);
      }
      if (this.schemeOverrides.has(old)) {
        this.schemeOverrides.set(next, this.schemeOverrides.get(old) || '');
        this.schemeOverrides.delete(old);
      }
      if (this.seriesOverrides.has(old)) {
        this.seriesOverrides.set(next, this.seriesOverrides.get(old) || '');
        this.seriesOverrides.delete(old);
      }
      this.seriesOverrides.set(next, oldSummary.series || '');
    }
    const newTrigger = (input.trigger ?? oldSummary.trigger).trim();
    this.triggerOverrides.set(next, newTrigger);
    const newScheme = (input.scheme ?? oldSummary.scheme ?? '').trim();
    this.schemeOverrides.set(next, newScheme);
    const newSeries = input.series !== undefined
      ? input.series.trim()
      : (oldSummary.series || '');
    this.seriesOverrides.set(next, newSeries);
    return {
      ok: true,
      old_name: old,
      name: next,
      trigger: newTrigger,
      scheme: newScheme,
      series: newSeries,
      series_changed: newSeries !== (oldSummary.series || ''),
      scheme_changed: newScheme !== (oldSummary.scheme || ''),
      recaption_required: newScheme !== (oldSummary.scheme || ''),
      renamed: next !== old,
      trigger_changed: newTrigger !== oldSummary.trigger,
      captions_updated: newTrigger !== oldSummary.trigger
        ? (this.itemsByProject[next] || []).filter((item) => item.captioned).length : 0,
      queue_jobs_updated: next !== old ? 1 : 0,
    };
  }

  async getDataset(name: string): Promise<DatasetDetail> {
    const summary = this.summary(name);
    const items = this.itemsByProject[name] ?? [];
    return {
      name,
      series: summary.series,
      items,
      trigger: summary.trigger,
      scheme: summary.scheme,
      built: summary.built,
      has_raw: summary.has_raw,
      recoverable: Boolean(summary.orphan),
      pending_sync: { count: 0, files: [] },
      preset: name === 'moonlit_anime' ? 'krea2' : name === 'ayaka_portrait' ? 'sdxl' : '',
      cfg: { mode: 'long', preset: name === 'moonlit_anime' ? 'krea2' : 'sdxl' },
      live: summary.live,
      stage: summary.stage,
      progress: summary.progress,
      hr_src: summary.hr_src,
      hr: summary.hr,
      crop_done: summary.crop_done,
      reviewed: summary.reviewed,
    };
  }
  async createI2iDataset(): Promise<DatasetDetail> {
    throw new Error('预览模式不支持新建 i2i 数据集');
  }
  async createT2iDataset(): Promise<DatasetDetail> {
    throw new Error('预览模式不支持新建 t2i 数据集');
  }
  async createI2iFromCollections(): Promise<DatasetDetail & { warnings?: string[] }> {
    throw new Error('预览模式不支持新建 i2i 数据集');
  }
  async addI2iCollections(): Promise<DatasetDetail & { warnings?: string[] }> {
    throw new Error('预览模式不支持 i2i 采集');
  }
  async importIntoDataset(): Promise<ImportResult> {
    throw new Error('预览模式不支持导入到数据集');
  }
  async importI2iSide(): Promise<I2iImportResult> {
    throw new Error('预览模式不支持 i2i 导入');
  }
  async removeI2iInbox(): Promise<DatasetDetail> {
    throw new Error('预览模式不支持 i2i 导入');
  }
  async addI2iPair(): Promise<DatasetDetail> {
    throw new Error('预览模式不支持 i2i 配对');
  }
  async removeI2iPair(): Promise<DatasetDetail> {
    throw new Error('预览模式不支持 i2i 配对');
  }
  async updateI2iPairCaption(_name: string, _pairId: string, _input: I2iPairCaptionInput): Promise<DatasetDetail> {
    throw new Error('预览模式不支持 i2i 打标');
  }
  async finalizeI2i(): Promise<DatasetDetail> {
    throw new Error('预览模式不支持 i2i 配对');
  }
  async startI2iCaption(): Promise<I2iCaptionResponse> {
    throw new Error('预览模式不支持 i2i 打标');
  }
  async buildI2i(): Promise<DatasetDetail> {
    throw new Error('预览模式不支持 i2i 组装');
  }
  thumbUrl(url: string) {
    return url;
  }

  async listJobs() { return [...this.jobs]; }

  async getJob(jobId: string): Promise<JobSnapshot> {
    const job = this.jobs.find((entry) => entry.id === jobId);
    if (!job) throw new Error('预览任务不存在');
    return {
      id: job.id, status: job.status, stage: job.stage, progress: job.progress,
      kind: job.kind, error: job.error || '', crop_done: Boolean(job.crop_done),
      cfg: job.cfg || null, events: this.recentEvents.get(jobId) || [], next: 0,
    };
  }

  async getReview(jobId: string) {
    if (jobId !== this.review.job_id) throw new Error('预览审核已结束');
    return { ...this.review, items: [...this.review.items], rejected: [...this.review.rejected] };
  }

  async findReviewJob(name: string) {
    return this.jobs.find((job) => job.name === name && job.status === 'review') ?? null;
  }

  async getSettings() { return { ...this.settings }; }
  async saveSettings(settings: UiSettings) { this.settings = { ...this.settings, ...settings }; }

  async getPresets(): Promise<PresetResponse> {
    return {
      default: 'sdxl',
      presets: [
        { id: 'sdxl', label: 'SDXL · Illustrious · 1024', resolution: 1024, bucket_min: 512, bucket_max: 1536, bucket_steps: 64, upscale_short_edge: 1280, note: '主流插画底座' },
        { id: 'krea2', label: 'Krea 2 · RAW 1024', resolution: 1024, bucket_min: 512, bucket_max: 2048, bucket_steps: 64, upscale_short_edge: 1536, note: 'RAW 训练 / Turbo 推理' },
        { id: 'moss-image-1536', label: 'Moss-Image · 1536', resolution: 1536, bucket_min: 768, bucket_max: 3072, bucket_steps: 64, upscale_short_edge: 2048, note: '高清档' },
      ],
    };
  }

  async getSchemes(): Promise<SchemeResponse> {
    return {
      default: 'anime_character',
      schemes: [
        { id: 'anime_character', label: '动漫角色', english_label: 'Anime character', description: '固定角色身份，变化场景与镜头。', trigger_policy: 'required', trigger_hint: '必填', uses_trigger: true, images: { min: 12, target: 25, max: 50 }, steps: { mode: 'linear', per_image: 120, min: 1500, max: 3500, checkpoint_every: 250 }, training: { rank: 32, alpha: 32, hint: '32/32 起步' } },
        { id: 'real_person', label: '真人角色', english_label: 'Real person', description: '保护真人身份，只描述可变化内容。', trigger_policy: 'required', trigger_hint: '必填', uses_trigger: true, images: { min: 15, target: 30, max: 60 }, steps: { mode: 'linear', per_image: 120, min: 1500, max: 3500, checkpoint_every: 250 }, training: { rank: 32, alpha: 32, hint: '32/32 起步' } },
        { id: 'style', label: '画风 / 风格', english_label: 'Style', description: '风格常驻，caption 只写内容。', trigger_policy: 'none', trigger_hint: '无需触发词', uses_trigger: false, images: { min: 20, target: 50, max: 120 }, steps: { mode: 'linear', per_image: 50, min: 1500, max: 3000, checkpoint_every: 250 }, training: { rank: 16, alpha: 16, hint: '16–32 起步' } },
        { id: 'scenery', label: '景色 / 场景', english_label: 'Scenery', description: '固定地点或场景语汇。', trigger_policy: 'required', trigger_hint: '必填', uses_trigger: true, images: { min: 20, target: 40, max: 100 }, steps: { mode: 'linear', per_image: 100, min: 1500, max: 3000, checkpoint_every: 250 }, training: { rank: 24, alpha: 24, hint: '24/24 起步' } },
      ],
    };
  }

  async getServerStatus() { return { running: true }; }
  async getVersion() { return { version: '0.15.0-preview' }; }
  async restartServer(): Promise<RestartServerResult> {
    throw new Error('设计预览模式下不能重启服务');
  }

  async createJob(input: CreateJobInput) {
    const id = 'preview-collect';
    this.jobs.push({ id, name: input.name, status: 'queued', stage: 'fetch', progress: 0, kind: 'pipeline', cfg: { ...input, mode: input.mode as CaptionMode, min_size: 512, safe: 'strict', preset: '' } });
    return { id };
  }

  async rejectFiles(jobId: string, files: string[]) {
    if (jobId !== this.review.job_id) throw new Error('预览审核已结束');
    const removed = this.review.items.filter((item) => files.includes(item.file));
    removed.forEach((item) => this.rejectedItems.set(item.file, item));
    this.review.items = this.review.items.filter((item) => !files.includes(item.file));
    this.review.rejected = [...new Set([...this.review.rejected, ...files])].sort();
    return { rejected: this.review.rejected };
  }

  async restoreFiles(jobId: string, files: string[]) {
    if (jobId !== this.review.job_id) throw new Error('预览审核已结束');
    const restored = files.filter((file) => this.rejectedItems.has(file));
    const restoredItems = restored.map((file) => this.rejectedItems.get(file)).filter(Boolean) as ReviewItem[];
    this.review.items = [...this.review.items, ...restoredItems].sort((a, b) => a.file.localeCompare(b.file));
    this.review.rejected = this.review.rejected.filter((file) => !restored.includes(file));
    restored.forEach((file) => this.rejectedItems.delete(file));
    return { restored };
  }

  async duplicateReviewItem(jobId: string, file: string) {
    if (jobId !== this.review.job_id) throw new Error('预览审核已结束');
    if (this.review.rejected.includes(file) || this.rejectedItems.has(file)) {
      throw new Error('已排除的图片不能复制；请先恢复它再试');
    }
    const item = this.review.items.find((entry) => entry.file === file);
    if (!item) throw new Error('图片不存在');
    const used = new Set([
      ...this.review.items.map((entry) => entry.file),
      ...this.review.rejected,
      ...this.rejectedItems.keys(),
    ].map((name) => {
      const match = /^(\d{4})\./.exec(name);
      return match ? Number(match[1]) : -1;
    }));
    let index = 0;
    while (used.has(index)) index += 1;
    const ext = (/\.([^.]+)$/.exec(file)?.[1] || 'jpg').toLowerCase();
    const duplicate: ReviewItem = {
      ...item,
      file: `${String(index).padStart(4, '0')}.${ext}`,
      url: makeImage(180 + index),
      cropped: false,
      src_size: null,
    };
    this.review.items = [...this.review.items, duplicate]
      .sort((a, b) => a.file.localeCompare(b.file));
    const dataset = this.jobs.find((job) => job.id === jobId)?.name;
    if (dataset) this.copyPreviewFolderAssignment(dataset, file, duplicate.file);
    return { ok: true, source: file, item: duplicate };
  }

  private folderState(name: string): ReviewFoldersState {
    let state = this.reviewFolders.get(name);
    if (!state) {
      state = {
        schema: 1, dataset: name, revision: 0, updated_at: '',
        unfiled_id: 'unfiled', folders: [], assignments: {}, degraded: false,
      };
      this.reviewFolders.set(name, state);
    }
    return state;
  }

  private folderSnapshot(name: string): ReviewFoldersState {
    return structuredClone(this.folderState(name));
  }

  private commitPreviewFolders(name: string, state: ReviewFoldersState) {
    state.revision += 1;
    state.updated_at = new Date().toISOString();
    this.reviewFolders.set(name, state);
  }

  private copyPreviewFolderAssignment(name: string, source: string, destination: string) {
    const state = this.folderState(name);
    const folderId = state.assignments[source];
    if (!folderId || source === destination) return;
    state.assignments[destination] = folderId;
    this.commitPreviewFolders(name, state);
  }

  async getReviewFolders(name: string) {
    return this.folderSnapshot(name);
  }

  async createReviewFolder(name: string, folderName: string) {
    const state = this.folderState(name);
    const value = folderName.trim();
    if (!value) throw new Error('文件夹名不能为空');
    if (state.folders.some((folder) => folder.name.toLocaleLowerCase()
      === value.toLocaleLowerCase())) {
      throw new Error(`已存在文件夹「${value}」`);
    }
    const now = new Date().toISOString();
    const folder: ReviewFolder = {
      id: `vf_${(++this.reviewFolderSeq).toString(16).padStart(10, '0')}`,
      name: value, created_at: now, updated_at: now,
    };
    state.folders = [...state.folders, folder];
    this.commitPreviewFolders(name, state);
    return this.folderSnapshot(name);
  }

  async renameReviewFolder(name: string, folderId: string, folderName: string) {
    const state = this.folderState(name);
    const folder = state.folders.find((entry) => entry.id === folderId);
    const value = folderName.trim();
    if (!folder) throw new Error('文件夹不存在');
    if (!value) throw new Error('文件夹名不能为空');
    folder.name = value;
    folder.updated_at = new Date().toISOString();
    this.commitPreviewFolders(name, state);
    return this.folderSnapshot(name);
  }

  async deleteReviewFolder(name: string, folderId: string) {
    const state = this.folderState(name);
    state.folders = state.folders.filter((entry) => entry.id !== folderId);
    state.assignments = Object.fromEntries(Object.entries(state.assignments)
      .filter(([, assigned]) => assigned !== folderId));
    this.commitPreviewFolders(name, state);
    return this.folderSnapshot(name);
  }

  async moveReviewItems(name: string, files: string[], folderId: string | null): Promise<ReviewFolderMoveResult> {
    const state = this.folderState(name);
    const target = !folderId || folderId === 'unfiled' ? '' : folderId;
    if (target && !state.folders.some((folder) => folder.id === target)) {
      throw new Error('文件夹不存在');
    }
    files.forEach((file) => {
      if (target) state.assignments[file] = target;
      else delete state.assignments[file];
    });
    this.commitPreviewFolders(name, state);
    return { ...this.folderSnapshot(name), moved: files };
  }

  async exportReviewZip(name: string, files: string[], jobId = '') {
    return {
      blob: new Blob([`preview review export for ${name}: ${files.length} images`], {
        type: 'application/zip',
      }),
      filename: `${jobId || name}_review_preview.zip`,
    };
  }

  async exportReviewDirectory(
    name: string, files: string[], targetDir: string, jobId = '',
  ): Promise<ReviewExportDirectoryResult> {
    const stamp = new Date().toISOString().replace(/\D/g, '').slice(0, 14);
    const folder = `${jobId || name}_review_${stamp}`;
    const path = `${targetDir.replace(/\/+$/, '')}/${folder}`;
    return {
      ok: true,
      kind: 'directory',
      path,
      manifest: `${path}/manifest.json`,
      count: files.length,
      size: 0,
      files,
    };
  }

  async cropReviewItem(jobId: string, file: string, box: { x: number; y: number; w: number; h: number }) {
    if (jobId !== this.review.job_id) throw new Error('预览审核已结束');
    const item = this.review.items.find((entry) => entry.file === file);
    if (!item) throw new Error('图片不存在');
    const orig = item.src_size || [item.width, item.height];
    item.src_size = orig;
    item.width = Math.max(1, Math.round(item.width * box.w));
    item.height = Math.max(1, Math.round(item.height * box.h));
    item.cropped = true;
    return { ok: true, file, size: [item.width, item.height], from_size: orig, orig_size: orig, bucket: { width: 1024, height: 1024 } } as CropSaveResult;
  }

  async restoreReviewCrop(jobId: string, file: string) {
    if (jobId !== this.review.job_id) throw new Error('预览审核已结束');
    const item = this.review.items.find((entry) => entry.file === file);
    if (!item || !item.src_size) return;
    [item.width, item.height] = item.src_size;
    item.src_size = null;
    item.cropped = false;
  }

  async setReviewPreset(_jobId: string, preset: string) { this.review.preset = preset; }
  async markCropDone(_jobId: string) { this.review.crop_done = true; }

  async submitReview(jobId: string, action: 'approve' | 'refetch') {
    const job = this.jobs.find((entry) => entry.id === jobId);
    if (!job) return;
    if (action === 'approve') {
      job.status = 'review'; job.progress = 0.45; job.stage = 'crop';
      job.crop_done = false;
      this.review.crop_done = false;
    } else {
      this.review.round += 1;
      this.review.crop_done = false;
      this.review.rejected = [];
      this.review.items = makeReviewItems(8).map((item, index) => ({ ...item, file: `preview_round2_${index + 1}.jpg`, url: makeImage(index + 22) }));
    }
  }

  async parkJob(jobId: string) { const job = this.jobs.find((entry) => entry.id === jobId); if (job) job.parked = true; }
  async cancelJob(jobId: string) { this.jobs = this.jobs.filter((job) => job.id !== jobId); }
  async extractEvenFrames(_jobId: string, _file: string, count: number) { return Array.from({ length: count }, (_, index) => `frame_${index + 1}.jpg`); }

  async getRawListing(name: string): Promise<RawListing> {
    const items = this.itemsByProject[name] ?? [];
    const rejected = (this.rawRejected.get(name) ?? []).map((item) => item.file).sort();
    return {
      name,
      preset: 'sdxl',
      rejected,
      rejected_count: rejected.length,
      items: items.map((item) => {
        const crop = this.rawCrops.get(`${name}/${item.file}`);
        return {
          file: item.file,
          url: item.url,
          media: 'image',
          source: 'fixture',
          width: crop?.width || item.size?.[0] || 1200,
          height: crop?.height || item.size?.[1] || 1500,
          cropped: Boolean(crop),
          src_size: crop?.src_size || null,
          cropV: crop?.cropV || 0,
        };
      }),
    };
  }

  async rejectRawFiles(name: string, files: string[]) {
    const items = this.itemsByProject[name] ?? [];
    const parked = this.rawRejected.get(name) ?? [];
    const unique = [...new Set(files)];
    const conflicts = unique.filter((file) => {
      const active = items.some((item) => item.file === file);
      const rejected = parked.some((item) => item.file === file);
      return active && rejected;
    });
    if (conflicts.length) throw new Error('_rejected/ 中已有同名文件，未移动任何内容');
    const changed: string[] = [];
    for (const file of unique) {
      const index = items.findIndex((item) => item.file === file);
      if (index < 0) {
        if (!parked.some((item) => item.file === file)) throw new Error(`not found: ${file}`);
        continue;
      }
      const [item] = items.splice(index, 1);
      parked.push(item);
      changed.push(file);
    }
    parked.sort((a, b) => a.file.localeCompare(b.file));
    this.rawRejected.set(name, parked);
    this.itemsByProject[name] = items;
    const rejected = parked.map((item) => item.file).sort();
    return { ok: true, name, rejected, changed, rejected_count: rejected.length, images: items.length };
  }

  async restoreRawFiles(name: string, files: string[]) {
    const items = this.itemsByProject[name] ?? [];
    const parked = this.rawRejected.get(name) ?? [];
    const unique = [...new Set(files)];
    const conflicts = unique.filter((file) => (
      items.some((item) => item.file === file) && parked.some((item) => item.file === file)
    ));
    if (conflicts.length) throw new Error('raw/ 中已有同名文件，拒绝覆盖');
    const restored: string[] = [];
    for (const file of unique) {
      const activeExists = items.some((item) => item.file === file);
      const index = parked.findIndex((item) => item.file === file);
      if (activeExists) {
        if (index >= 0) throw new Error('raw/ 中已有同名文件，拒绝覆盖');
        continue;
      }
      if (index < 0) throw new Error(`not found: ${file}`);
      const [item] = parked.splice(index, 1);
      items.push(item);
      restored.push(file);
    }
    items.sort((a, b) => a.file.localeCompare(b.file));
    this.itemsByProject[name] = items;
    this.rawRejected.set(name, parked);
    const rejected = parked.map((item) => item.file).sort();
    return {
      ok: true, name, rejected, restored, changed: restored,
      rejected_count: rejected.length, images: items.length,
    };
  }

  async importRawImages(name: string, _files: File[], _origin: 'picker' | 'drop' | 'paste'): Promise<RawImportResult> {
    return { ok: true, name, imported: 0, files: [], skipped: {} };
  }

  async cropRawItem(name: string, file: string, box: { x: number; y: number; w: number; h: number }) {
    const item = this.itemsByProject[name]?.find((entry) => entry.file === file);
    const key = `${name}/${file}`;
    const previous = this.rawCrops.get(key);
    const sourceSize: [number, number] = previous?.src_size || (item?.size as [number, number]) || [1200, 1500];
    const currentWidth = previous?.width || sourceSize[0];
    const currentHeight = previous?.height || sourceSize[1];
    const size: [number, number] = [Math.max(1, Math.round(currentWidth * box.w)), Math.max(1, Math.round(currentHeight * box.h))];
    this.rawCrops.set(key, { width: size[0], height: size[1], src_size: sourceSize, cropV: Date.now() });
    return { ok: true, file, size, from_size: [currentWidth, currentHeight], orig_size: sourceSize, bucket: { width: 1024, height: 1024 } } as CropSaveResult;
  }

  async restoreRawCrop(name: string, file: string) {
    this.rawCrops.delete(`${name}/${file}`);
  }

  async updateCaption(name: string, file: string, caption: string) {
    const item = this.itemsByProject[name]?.find((entry) => entry.file === file);
    if (!item) throw new Error('图片不存在');
    item.caption = caption;
    item.captioned = Boolean(caption.trim());
  }

  async recaptionItem(name: string, file: string) {
    const caption = `A refined character study with soft directional light, ${CAPTIONS[file.length % CAPTIONS.length].toLowerCase()}`;
    await this.updateCaption(name, file, caption);
    return { caption };
  }

  async deleteItem(name: string, file: string) {
    this.itemsByProject[name] = (this.itemsByProject[name] ?? []).filter((item) => item.file !== file);
    const folders = this.reviewFolders.get(name);
    if (folders) {
      delete folders.assignments[file];
      this.commitPreviewFolders(name, folders);
    }
  }

  async duplicateDatasetItem(name: string, file: string) {
    const items = this.itemsByProject[name] ?? [];
    const item = items.find((entry) => entry.file === file);
    if (!item) throw new Error('图片不存在');
    const used = new Set(items.map((entry) => {
      const match = /^(\d{4})\./.exec(entry.file);
      return match ? Number(match[1]) : -1;
    }));
    let index = 0;
    while (used.has(index)) index += 1;
    const ext = (/\.([^.]+)$/.exec(file)?.[1] || 'jpg').toLowerCase();
    const duplicate: DatasetItem = { ...item, file: `${String(index).padStart(4, '0')}.${ext}` };
    this.itemsByProject[name] = [...items, duplicate];
    this.copyPreviewFolderAssignment(name, file, duplicate.file);
    return { ok: true, source: file, item: duplicate };
  }

  async uploadItems(name: string, files: File[]) {
    const current = this.itemsByProject[name] ?? [];
    const additions = files.map((_, index) => ({ ...makeItems(1, current.length + index, false)[0] }));
    this.itemsByProject[name] = [...current, ...additions];
  }

  async startCaption(name: string, _mode: string, _force: boolean): Promise<StageStartResponse> {
    const id = `preview-caption-${Date.now()}`;
    this.jobs.push({ id, name, status: 'running', stage: 'caption', progress: 0, kind: 'caption' });
    return { job_id: id };
  }

  async startFetch(name: string, count: number): Promise<StageStartResponse> {
    const id = `preview-fetch-${Date.now()}`;
    this.jobs.push({ id, name, status: 'queued', stage: 'fetch', progress: 0, kind: 'topup' });
    window.setTimeout(() => {
      const job = this.jobs.find((entry) => entry.id === id);
      if (job) { job.status = 'review'; job.progress = 0.6; }
      this.review.job_id = id;
      this.review.items = makeReviewItems(count).map((item, index) => ({ ...item, file: `topup_${index + 1}.jpg`, url: makeImage(90 + index) }));
      this.review.rejected = [];
      this.review.crop_done = false;
    }, 900);
    return { job_id: id };
  }

  async getUpscaleStatus(name: string): Promise<UpscaleStatus> {
    const items = this.itemsByProject[name] ?? [];
    return { name, preset: 'sdxl', summary: {}, hr_files: Math.floor(items.length * 0.45), hr_src_files: Math.floor(items.length * 0.45), crop_done: false, total: items.length, needed: Math.ceil(items.length * 0.55), pending: Math.ceil(items.length * 0.35), files: [], failures: [] };
  }

  async startUpscale(name: string, _input: { preset?: string; base_url?: string; workflow?: string; force?: boolean }): Promise<StageStartResponse> {
    const id = `preview-upscale-${Date.now()}`;
    this.jobs.push({ id, name, status: 'running', stage: 'upscale', progress: 0, kind: 'upscale' });
    return { job_id: id };
  }

  private comfyInstances: ComfyInstance[] = [{
    id: 'ep_preview', name: 'SeedVR2 · Modal T4',
    url: 'https://preview--seedvr2.modal.run', has_proxy_token: true,
    workflow: '', color_correction: 'wavelet', max_short_edge: 1280,
    max_resolution: 2048, created: 0, updated: 0,
  }];
  private comfyActiveId = 'ep_preview';

  private comfySnapshot(): ComfyUIConfig {
    const active = this.comfyInstances.find((item) => item.id === this.comfyActiveId)
      ?? this.comfyInstances[0];
    return {
      url: active.url, workflow: active.workflow,
      color_correction: active.color_correction,
      max_short_edge: active.max_short_edge,
      max_resolution: active.max_resolution,
      has_proxy_token: active.has_proxy_token,
      active_id: active.id,
      instances: structuredClone(this.comfyInstances),
    };
  }

  async getComfyStatus(_url: string): Promise<ComfyStatus> { return { reachable: true, detail: 'ComfyUI 0.3.68 · CUDA/MPS ready' }; }
  async getComfyConfig(): Promise<ComfyUIConfig> {
    return this.comfySnapshot();
  }
  async saveComfyConfig(input: Partial<ComfyUIConfig> & { proxy_token?: string | null }): Promise<ComfyUIConfig> {
    const active = this.comfyInstances.find((item) => item.id === this.comfyActiveId) ?? this.comfyInstances[0];
    if (input.url !== undefined) active.url = input.url;
    if (input.workflow !== undefined) active.workflow = input.workflow;
    if (input.color_correction !== undefined) active.color_correction = input.color_correction;
    if (input.max_short_edge !== undefined) active.max_short_edge = input.max_short_edge;
    if (input.max_resolution !== undefined) active.max_resolution = input.max_resolution;
    if (input.proxy_token) active.has_proxy_token = true;
    return this.comfySnapshot();
  }
  async testComfyConfig(_input: { url?: string; proxy_token?: string | null }): Promise<ComfyStatus> {
    return { reachable: true, detail: 'T4 · 16GB · SeedVR2 3B ready' };
  }
  async createComfyInstance(input: ComfyInstanceInput & { url: string }): Promise<ComfyUIConfig> {
    const instance: ComfyInstance = {
      id: `ep_preview_${this.comfyInstances.length + 1}`,
      name: input.name || input.url,
      url: input.url,
      has_proxy_token: Boolean(input.proxy_token),
      workflow: input.workflow || '',
      color_correction: input.color_correction || 'wavelet',
      max_short_edge: input.max_short_edge || 1280,
      max_resolution: input.max_resolution || 2048,
      created: nowSeconds(), updated: nowSeconds(),
    };
    this.comfyInstances = [...this.comfyInstances, instance];
    this.comfyActiveId = instance.id;
    return this.comfySnapshot();
  }
  async updateComfyInstance(instanceId: string, input: ComfyInstanceInput): Promise<ComfyUIConfig> {
    const instance = this.comfyInstances.find((item) => item.id === instanceId);
    if (!instance) throw new Error('预览 ComfyUI 实例不存在');
    if (input.name !== undefined) instance.name = input.name;
    if (input.url !== undefined) instance.url = input.url;
    if (input.workflow !== undefined) instance.workflow = input.workflow;
    if (input.color_correction !== undefined) instance.color_correction = input.color_correction;
    if (input.max_short_edge !== undefined) instance.max_short_edge = input.max_short_edge;
    if (input.max_resolution !== undefined) instance.max_resolution = input.max_resolution;
    if (input.proxy_token) instance.has_proxy_token = true;
    instance.updated = nowSeconds();
    return this.comfySnapshot();
  }
  async deleteComfyInstance(instanceId: string): Promise<ComfyUIConfig> {
    if (this.comfyInstances.length <= 1) throw new Error('至少保留一个实例');
    this.comfyInstances = this.comfyInstances.filter((item) => item.id !== instanceId);
    if (this.comfyActiveId === instanceId) this.comfyActiveId = this.comfyInstances[0].id;
    return this.comfySnapshot();
  }
  async selectComfyInstance(instanceId: string): Promise<ComfyUIConfig> {
    if (!this.comfyInstances.some((item) => item.id === instanceId)) {
      throw new Error('预览 ComfyUI 实例不存在');
    }
    this.comfyActiveId = instanceId;
    return this.comfySnapshot();
  }
  async testComfyInstance(_instanceId: string, _timeout?: number): Promise<ComfyStatus> {
    return { reachable: true, detail: 'SeedVR2 3B ready · 冷启动 0s（预览）' };
  }
  async getCropStatus(name: string): Promise<CropStatus> {
    const items = this.itemsByProject[name] ?? [];
    const job = this.jobs.find((entry) => entry.name === name && entry.stage === 'crop');
    const done = Boolean(job?.crop_done);
    return {
      name, done, total: items.length, cropped: done ? items.length : 0, skipped: 0,
      preset: 'sdxl', preset_label: 'SDXL · 1024', upscale_needed: 0,
      items: items.map((item) => ({
        file: item.file, source_url: item.url, url: item.url,
        final_url: item.url, source_variant: 'hr_src',
        source_size: (item.size as [number, number]) || [1024, 1024],
        width: item.width || 1024, height: item.height || 1024,
        cropped: false, skipped: false, has_final: true, cropV: 0,
      })),
    };
  }
  async cropUpscaledItem(name: string, file: string, box: { x: number; y: number; w: number; h: number }) {
    return this.cropRawItem(name, file, box);
  }
  async restoreUpscaledCrop(name: string, file: string) {
    return this.restoreRawCrop(name, file);
  }
  async skipUpscaledCrop(_name: string, _file: string) {}
  async finishCrop(_name: string) {
    const job = this.jobs.find((entry) => entry.name === _name && entry.stage === 'crop');
    if (job) {
      job.crop_done = true;
      job.status = 'done';
      job.stage = 'build';
      job.progress = 1;
      this.builtProjects.add(_name);
      const items = this.itemsByProject[_name] ?? [];
      items.forEach((item, index) => {
        item.caption = CAPTIONS[index % CAPTIONS.length];
        item.captioned = true;
      });
    }
    return { ok: true, done: true, files: (this.itemsByProject[_name] ?? []).length };
  }

  async normalizeDataset(_name: string, preset: string): Promise<NormalizeResponse> {
    return { preset, long_edge_cap: 2048, normalized: 12, unchanged: 4, cached: 2, failed: 0, total: 18, note: '预览数据：没有修改本地文件。' };
  }

  async createPack(_name: string, _preset: string): Promise<PackResponse> {
    return { train_config: 'data/dataset/moonlit_anime/train_network.toml', status: 'ready with warnings', report: { images: 24, bucket: { crop_median: 0.061 }, captions: { coverage: 1 } }, warnings: ['2 张图片短边低于训练分辨率，建议先放大。'] };
  }

  async rebuildDataset() {}
  async syncPending(name: string): Promise<DatasetSyncResult> {
    const items = this.itemsByProject[name] ?? [];
    const captioned = items.filter((item) => item.captioned).length;
    const counts = { images: items.length, captioned, uncaptioned: items.length - captioned };
    return {
      ok: true,
      appended: [],
      appended_count: 0,
      counts,
      ...counts,
      pending_sync: { count: 0, files: [] },
      last_sync: new Date().toISOString(),
    };
  }
  async recoverDataset(name: string, _trigger: string): Promise<StageStartResponse> {
    const id = `preview-recover-${Date.now()}`;
    const items = makeReviewItems(9).map((item, index) => ({
      ...item,
      file: `recover_${String(index + 1).padStart(3, '0')}.jpg`,
      url: makeImage(index + 40),
    }));
    this.jobs.push({ id, name, status: 'review', stage: 'fetch', progress: 0.3, kind: 'recover', crop_done: false });
    this.review = {
      job_id: id,
      status: 'review',
      round: 0,
      can_refetch: false,
      items,
      crop_done: false,
      preset: 'sdxl',
      upscale: false,
      rejected: [],
    };
    return { job_id: id };
  }
  async deleteDataset() { throw new Error('设计预览不会删除真实数据。退出预览后可在真实工作台操作。'); }
  async bulkDeleteDatasets(_names: string[], _raw: boolean, _cancelReview = false): Promise<BulkDeleteDatasetsResult> {
    throw new Error('设计预览不会删除真实数据。退出预览后可在真实工作台操作。');
  }
  async mergeDatasets(input: { names: string[]; name: string; trigger: string; overwrite?: boolean }): Promise<MergeDatasetsResult> {
    return { ok: true, name: input.name, images: input.names.length, captioned: input.names.length, sources: input.names };
  }
  async discardRaw(_name?: string, _cancelReview = false) {
    throw new Error('设计预览不会删除真实数据。退出预览后可在真实工作台操作。');
  }
  exportUrl(_name: string, trigger: string) { return `data:text/plain;charset=utf-8,${encodeURIComponent(`preview export${trigger ? `\ntrigger: ${trigger}` : ''}`)}`; }
  async hfDownloadCommand(repo: string, path: string, tool: 'curl' | 'wget' | 'aria2c' = 'curl') {
    const url = 'https://huggingface.co/' + repo + '/resolve/main/' + path;
    const file = path.split('/').pop() || 'file';
    const header = 'Authorization: Bearer $HF_TOKEN';
    const command = tool === 'wget'
      ? 'wget -c --header=' + JSON.stringify(header) + ' -O ' + JSON.stringify(file) + ' ' + JSON.stringify(url)
      : tool === 'aria2c'
        ? 'aria2c -c --header=' + JSON.stringify(header) + ' -o ' + JSON.stringify(file) + ' ' + JSON.stringify(url)
        : 'curl -L -C - -H ' + JSON.stringify(header) + ' ' + JSON.stringify(url) + ' -o ' + JSON.stringify(file);
    return { command, url, file, tool };
  }

  async importDataset(_files: File[], name: string, _trigger: string, _series = ''): Promise<ImportResult> {
    return { name: name || 'imported_preview', imported: 8, captioned: 8, skipped: {}, near_duplicates: [] };
  }

  private piDefaultAgentModel(): AgentRuntimeModel {
    return { provider_id: 'deepseek', model_id: 'deepseek-v4-pro', model_name: 'DeepSeek V4 Pro' };
  }

  private effectiveAgentModel(): AgentRuntimeModel {
    const selected = this.agentModelSelection;
    if (selected && this.agentModels.some((model) => (
      model.provider_id === selected.provider_id && model.model_id === selected.model_id
    ))) {
      return structuredClone(selected);
    }
    return this.piDefaultAgentModel();
  }

  private agentModelCatalog(): AgentModelCatalog {
    const selected = this.agentModelSelection ? structuredClone(this.agentModelSelection) : null;
    const piDefault = this.piDefaultAgentModel();
    const effective = this.effectiveAgentModel();
    return {
      ok: true,
      error: '',
      agent_dir: '/tmp/pi-agent',
      selected,
      selection_valid: selected
        ? this.agentModels.some((model) => (
            model.provider_id === selected.provider_id && model.model_id === selected.model_id
          ))
        : null,
      effective,
      pi_default: piDefault,
      models: structuredClone(this.agentModels),
      warnings: [],
    };
  }

  async getAgentStatus(): Promise<AgentStatus> {
    const model = this.effectiveAgentModel();
    return {
      available: true, error: null,
      running: [...this.agentSessions.values()].filter((session) => session.status === 'running').length,
      runtime: 'pi-agent', runtime_path: 'pi_runtime/src/main.mjs',
      runtime_version: '1.7.0', node_version: 'v24.20.0', agent_dir: 'data/agent/runtime',
      global_config_used: false,
      model,
      model_name: model.model_name || model.model_id,
      model_source: this.agentModelSelection ? 'studio' : 'pi-default',
      pi_default_model: this.piDefaultAgentModel(),
      shell_available: true, warnings: [],
    };
  }

  async listAgentMcp(): Promise<AgentMcpCatalog> {
    const tools = [
      { name: 'ldp_list_datasets', group: 'ldp', description: '列出 data/ 下的采集与数据集：阶段、张数、打标覆盖和训练底座。' },
      { name: 'ldp_contact_sheet', group: 'ldp', description: '生成联系表；inline=True 时把图片一起返回，供视觉判断。' },
      { name: 'ldp_fetch', group: 'ldp', description: '从 danbooru / bing / google 等来源采集图片到 data/raw。' },
      { name: 'ldp_caption', group: 'ldp', description: '用本地 JoyCaption 给采集图片补打标。' },
      { name: 'ldp_build', group: 'ldp', description: '把采集图片按 _hr > _norm > 原图组装成 kohya 数据集。' },
      { name: 'studio_create_job', group: 'studio', description: '创建带人工审核门的 Studio 采集任务。' },
      { name: 'studio_i2i_from_collections', group: 'studio', description: '把两个已有采集按同名文件配对成 i2i 数据集。' },
      { name: 'studio_workflow_start', group: 'studio', description: '启动从采集/数据集到测试、确认、正式训练的持久工作流。' },
      { name: 'studio_status', group: 'studio', description: '检查 Studio 是否可达，以及 studio_* 工具是否已注册。' },
    ];
    return {
      ok: true, server: 'latent-forge', studio_available: true,
      count: tools.length, tools, warnings: [],
    };
  }

  async listAgentModels(): Promise<AgentModelCatalog> {
    return this.agentModelCatalog();
  }

  async getAgentAuth(): Promise<AgentAuthConfig> {
    const providerIds = new Set(['deepseek', 'opencode-go', ...this.agentCustom.keys()]);
    const providers = [...providerIds].map((provider_id) => {
      const custom = this.agentCustom.get(provider_id);
      const keyless = Boolean(custom?.keyless);
      return {
        provider_id,
        auth_type: (this.agentAuth.get(provider_id) || '') as 'api_key' | 'oauth' | '',
        configured: this.agentAuth.has(provider_id) || keyless,
        custom: Boolean(custom),
        base_url: custom?.base_url || '',
        keyless,
      };
    });
    return {
      ok: true,
      agent_dir: 'data/agent/runtime',
      auth_path: 'data/agent/runtime/auth.json',
      global_config_used: false,
      default_provider: 'deepseek',
      default_model: 'deepseek-v4-pro',
      providers,
      warnings: [],
      methods: [
        { id: 'api_key', label: 'API Key' },
        { id: 'oauth', label: 'OAuth / 从全局 Pi 导入' },
      ],
    };
  }

  async saveAgentAuth(input: AgentAuthInput): Promise<AgentAuthConfig> {
    if (input.base_url !== undefined) {
      if (!input.base_url.trim()) throw new Error('Base URL 不能为空');
      let parsed: URL;
      try {
        parsed = new URL(input.base_url.trim());
      } catch {
        throw new Error('Base URL 必须是合法的 http:// 或 https:// 地址');
      }
      if (!['http:', 'https:'].includes(parsed.protocol) || !parsed.hostname) {
        throw new Error('Base URL 必须是合法的 http:// 或 https:// 地址');
      }
      const existing = this.agentCustom.get(input.provider_id);
      const keyless = input.api_key?.trim()
        ? false
        : this.agentAuth.has(input.provider_id) ? false : (existing?.keyless ?? true);
      this.agentCustom.set(input.provider_id, {
        base_url: input.base_url.trim().replace(/\/+$/, ''),
        keyless,
      });
      if (!input.api_key?.trim()) return this.getAgentAuth();
    }
    if (input.method === 'api_key' && !input.api_key?.trim()) throw new Error('API Key 不能为空');
    this.agentAuth.set(input.provider_id, input.method === 'custom' ? 'api_key' : input.method);
    return this.getAgentAuth();
  }

  async clearAgentAuth(providerId: string): Promise<AgentAuthConfig> {
    this.agentAuth.delete(providerId);
    const custom = this.agentCustom.get(providerId);
    if (custom) this.agentCustom.set(providerId, { ...custom, keyless: true });
    return this.getAgentAuth();
  }

  async saveAgentModel(selection: ModelSelection): Promise<AgentModelCatalog> {
    const match = this.agentModels.find((model) => (
      model.provider_id === selection.provider_id && model.model_id === selection.model_id
    ));
    if (!match) throw new Error(`模型 ${selection.provider_id}/${selection.model_id} 不在预览模型中`);
    this.agentModelSelection = {
      provider_id: match.provider_id,
      model_id: match.model_id,
      model_name: match.model_name,
      selection_source: 'studio',
    };
    return this.agentModelCatalog();
  }

  async clearAgentModel(): Promise<AgentModelCatalog> {
    this.agentModelSelection = null;
    return this.agentModelCatalog();
  }

  private modelSettingsFor(providerId = ''): ModelProviderSettings {
    const activeId = providerId || this.modelSelection.provider_id || this.modelProviders[0]?.id || '';
    const provider = this.modelProviders.find((item) => item.id === activeId) || null;
    const models = structuredClone(PREVIEW_MODELS[activeId] || []);
    const matching = this.modelSelection.provider_id === activeId
      && models.some((model) => model.id === this.modelSelection.model_id && model.available);
    return {
      providers: structuredClone(this.modelProviders),
      provider: provider ? structuredClone(provider) : null,
      models,
      models_status: 'ok',
      models_detail: '',
      models_cached: false,
      selection: structuredClone(this.modelSelection),
      validation: matching
        ? { status: 'valid', detail: '模型在 Provider 的可用列表中', checked_at: nowSeconds(), suggestions: [] }
        : {
            status: 'invalid',
            detail: this.modelSelection.provider_id === activeId
              ? `Provider 的模型列表中没有 ${this.modelSelection.model_id}`
              : '当前默认模型属于另一个 Provider',
            checked_at: nowSeconds(),
            suggestions: models.filter((model) => model.available).map((model) => model.id).slice(0, 5),
          },
      config_path: 'data/model_providers.json',
    };
  }

  async getModelSettings(providerId = '', _refresh = false): Promise<ModelProviderSettings> {
    return this.modelSettingsFor(providerId);
  }

  async saveModelSettings(selection: ModelSelection): Promise<ModelProviderSettings> {
    this.modelSelection = structuredClone(selection);
    return this.modelSettingsFor(selection.provider_id);
  }

  async listModelProviders(): Promise<ModelProvider[]> {
    return structuredClone(this.modelProviders);
  }

  async createModelProvider(input: ModelProviderInput): Promise<ModelProvider> {
    const provider: ModelProvider = {
      id: `studio_preview_${Date.now()}`,
      name: input.name || 'Studio Provider',
      base_url: input.base_url || '',
      wire_api: input.wire_api || 'chat-completions',
      source: 'studio', editable: true,
      has_token: Boolean(input.api_key), auth_kind: 'studio',
      manual_models: input.manual_models || [],
      allow_unverified: Boolean(input.allow_unverified),
      compatible: true,
    };
    this.modelProviders.push(provider);
    PREVIEW_MODELS[provider.id] = (provider.manual_models || []).map((id) => ({
      id, display_name: id, provider_id: provider.id, source: 'manual',
      available: provider.allow_unverified, verification: 'unverified',
    }));
    return structuredClone(provider);
  }

  async updateModelProvider(providerId: string, input: ModelProviderInput): Promise<ModelProvider> {
    const provider = this.modelProviders.find((item) => item.id === providerId);
    if (!provider) throw new Error('预览 Provider 不存在');
    Object.assign(provider, {
      name: input.name || provider.name,
      base_url: input.base_url || provider.base_url,
      wire_api: input.wire_api || provider.wire_api,
      has_token: input.api_key ? true : provider.has_token,
      manual_models: input.manual_models || provider.manual_models,
      allow_unverified: input.allow_unverified ?? provider.allow_unverified,
    });
    return structuredClone(provider);
  }

  async deleteModelProvider(providerId: string): Promise<void> {
    this.modelProviders = this.modelProviders.filter((item) => item.id !== providerId);
  }

  async testModelProvider(providerId: string) {
    const provider = this.modelProviders.find((item) => item.id === providerId);
    if (!provider) throw new Error('预览 Provider 不存在');
    return {
      ok: true, provider: structuredClone(provider),
      models: structuredClone(PREVIEW_MODELS[providerId] || []),
      status: 'ok', provider_id: providerId, detail: '预览连接成功', fetched_at: nowSeconds(),
    };
  }

  async listAgentSessions(limit = 20): Promise<AgentSessionSummary[]> {
    return [...this.agentSessions.values()]
      .sort((a, b) => b.updated - a.updated)
      .slice(0, limit)
      .map((session) => ({
        id: session.id,
        title: session.title,
        created: session.created,
        updated: session.updated,
        status: session.status,
        message_count: session.messages.length,
        preview: [...session.messages].reverse().find((message) => message.role === 'assistant')?.text.slice(0, 120) || '尚无消息',
        context_available: session.context_available,
      }));
  }

  async createAgentSession(context: AgentContext, title = ''): Promise<AgentSession> {
    const now = nowSeconds();
    const session: AgentSession = {
      id: `preview-agent-${Date.now().toString(36)}`,
      title: title || (context.project ? `${context.project} · 任务助手` : '新任务'),
      created: now,
      updated: now,
      status: 'idle',
      context,
      runtime_model: this.effectiveAgentModel(),
      context_available: true,
      messages: [],
    };
    this.agentSessions.set(session.id, session);
    return structuredClone(session);
  }

  async getAgentSession(sessionId: string): Promise<AgentSession> {
    const session = this.agentSessions.get(sessionId);
    if (!session) throw new Error('预览会话不存在');
    return structuredClone(session);
  }

  async renameAgentSession(sessionId: string, title: string): Promise<AgentSession> {
    const session = this.agentSessions.get(sessionId);
    if (!session) throw new Error('预览会话不存在');
    session.title = title.trim().slice(0, 120) || '新对话';
    this.emitAgent(session);
    return structuredClone(session);
  }

  async deleteAgentSession(sessionId: string): Promise<void> {
    if (this.agentSessions.get(sessionId)?.status === 'running') {
      throw new Error('对话正在执行任务，停止后才能删除');
    }
    this.agentSessions.delete(sessionId);
  }

  private emitAgent(session: AgentSession) {
    session.updated = nowSeconds();
    const snapshot = structuredClone(session);
    this.agentSubscribers.get(session.id)?.forEach((handler) => handler({ type: 'session', session: snapshot }));
  }

  private appendAgentMessage(session: AgentSession, message: AgentMessage) {
    const existing = session.messages.findIndex((item) => item.id === message.id);
    if (existing >= 0) session.messages[existing] = message;
    else session.messages.push(message);
    this.emitAgent(session);
  }

  async sendAgentMessage(sessionId: string, text: string, context: AgentContext): Promise<AgentSession> {
    const session = this.agentSessions.get(sessionId);
    if (!session) throw new Error('预览会话不存在');
    if (session.status === 'running') throw new Error('Agent 正在执行上一条任务');
    session.context = context;
    session.status = 'running';
    const userMessage: AgentMessage = { id: `user-${Date.now()}`, role: 'user', text, ts: nowSeconds() };
    session.messages.push(userMessage);
    this.emitAgent(session);
    const timers: number[] = [];
    const fetchRequested = /采集|抓取|fetch/i.test(text);
    const thinkingId = `thinking-${Date.now()}`;
    const thinkingText = fetchRequested
      ? '先确认采集目标和现有队列，再把任务停在人工审核门。'
      : '先读取当前项目的阶段和数据集状态，再决定下一步。';
    timers.push(window.setTimeout(() => {
      this.appendAgentMessage(session, {
        id: thinkingId, role: 'thinking', text: thinkingText,
        status: 'in_progress', ts: nowSeconds(),
      });
    }, 120));
    timers.push(window.setTimeout(() => {
      this.appendAgentMessage(session, {
        id: thinkingId, role: 'thinking', text: thinkingText,
        status: 'completed', ts: nowSeconds(),
      });
    }, 900));
    const toolId = `tool-${Date.now()}`;
    const toolName = fetchRequested ? 'ldp_fetch' : 'ldp_list_datasets';
    const toolArgs = fetchRequested
      ? { sources: ['danbooru'], tags: 'example_character', name: 'preview_collection', limit: 30 }
      : {};
    timers.push(window.setTimeout(() => {
      this.appendAgentMessage(session, {
        id: toolId,
        role: 'tool',
        item_id: toolId,
        server: 'latent-forge',
        tool: toolName,
        arguments: toolArgs,
        status: 'in_progress',
        ts: nowSeconds(),
      });
    }, 350));
    timers.push(window.setTimeout(() => {
      this.appendAgentMessage(session, {
        id: toolId,
        role: 'tool',
        item_id: toolId,
        server: 'latent-forge',
        tool: toolName,
        arguments: toolArgs,
        status: 'completed',
        result_preview: fetchRequested
          ? '{"added":30,"total":30,"name":"preview_collection","note":"设计预览不会下载真实图片"}'
          : '{"datasets":5,"needs_review":1,"partial_caption":1,"ready":2}',
        ts: nowSeconds(),
      });
    }, 1100));
    timers.push(window.setTimeout(() => {
      const reply = fetchRequested
        ? '设计预览里已模拟完成采集：候选任务 `preview_collection`，30 张，下一步会停在审核阶段。\n\n真实页面里我会通过 `ldp_fetch` 或 `studio_create_job` 执行。'
        : `### 工作区检查\n\n${context.project ? `项目 \`${context.project}\` 可用。` : ''}\n\n- **待审核**：1 个项目\n- **待补打标**：1 个项目\n\n建议先处理待审核批次，再补齐 \`caption\`。`;
      this.appendAgentMessage(session, { id: `assistant-${Date.now()}`, role: 'assistant', text: reply, ts: nowSeconds() });
      session.status = 'idle';
      this.emitAgent(session);
    }, 1700));
    this.agentTimers.set(sessionId, timers);
    return structuredClone(session);
  }

  async cancelAgentTurn(sessionId: string): Promise<AgentSession> {
    const session = this.agentSessions.get(sessionId);
    if (!session) throw new Error('预览会话不存在');
    (this.agentTimers.get(sessionId) || []).forEach((timer) => window.clearTimeout(timer));
    this.agentTimers.delete(sessionId);
    session.status = 'idle';
    session.messages.push({ id: `cancel-${Date.now()}`, role: 'error', text: '任务已停止（预览）。', ts: nowSeconds() });
    this.emitAgent(session);
    return structuredClone(session);
  }

  async getFizgig(): Promise<FizgigState> {
    return structuredClone(this.fizgig);
  }

  async saveFizgig(input: FizgigConnectionInput): Promise<FizgigState> {
    if (input.url !== undefined) this.fizgig.url = input.url;
    if (input.proxy_token) this.fizgig.has_proxy_token = true;
    if (input.family !== undefined) this.fizgig.family = input.family;
    if (input.preset !== undefined) this.fizgig.preset = input.preset;
    if (input.epochs !== undefined) this.fizgig.epochs = input.epochs;
    if (input.megapixels !== undefined) this.fizgig.megapixels = input.megapixels;
    if (input.lora_name !== undefined) this.fizgig.lora_name = input.lora_name;
    if (input.sample_prompt !== undefined) this.fizgig.sample_prompt = input.sample_prompt;
    if (input.sample_prompts !== undefined) {
      this.fizgig.sample_prompts = [...input.sample_prompts];
      this.fizgig.sample_prompt = input.sample_prompts.join('\n');
    }
    this.fizgig.connected = true;
    this.fizgig.detail = 'Fizgig 已连接 · NVIDIA L4';
    return structuredClone(this.fizgig);
  }

  private fizgigInstances: FizgigInstance[] = [{
    id: 'fz_preview',
    name: 'Modal L4',
    url: 'https://preview--fizgig.modal.run',
    has_proxy_token: true,
    has_password: false,
    launcher: {
      host: '', workdir: '/opt/fizgig',
      start_command: 'bash /opt/fizgig/start.sh',
      stop_command: "pkill -f 'bootstrap.py serve'",
      health_url: '', startup_timeout_seconds: 600, stop_timeout_seconds: 60,
    },
    created: 0, updated: 0,
  }, {
    id: 'fz_local',
    name: '本机 tunnel',
    url: 'http://127.0.0.1:18081',
    has_proxy_token: false,
    has_password: false,
    launcher: {
      host: '', workdir: '/opt/fizgig',
      start_command: 'bash /opt/fizgig/start.sh',
      stop_command: "pkill -f 'bootstrap.py serve'",
      health_url: 'http://127.0.0.1:18081',
      startup_timeout_seconds: 600, stop_timeout_seconds: 60,
    },
    created: 0, updated: 0,
  }];
  private fizgigActiveId = 'fz_preview';

  private fizgigInstancePayload(): FizgigInstances {
    return { active_id: this.fizgigActiveId, instances: structuredClone(this.fizgigInstances) };
  }

  async getFizgigInstances(): Promise<FizgigInstances> {
    return this.fizgigInstancePayload();
  }

  async createFizgigInstance(input: FizgigInstanceInput): Promise<FizgigInstances> {
    const instance: FizgigInstance = {
      id: `fz_preview_${this.fizgigInstances.length + 1}`,
      name: input.name || input.url || '新实例',
      url: input.url || '',
      has_proxy_token: Boolean(input.proxy_token),
      has_password: Boolean(input.password),
      launcher: {
        host: '', workdir: '', start_command: '', stop_command: '',
        health_url: '', startup_timeout_seconds: 600, stop_timeout_seconds: 60,
        ...(input.launcher || {}),
      },
      created: nowSeconds(), updated: nowSeconds(),
    };
    this.fizgigInstances = [...this.fizgigInstances, instance];
    this.fizgigActiveId = instance.id;
    return this.fizgigInstancePayload();
  }

  async updateFizgigInstance(instanceId: string, input: FizgigInstanceInput): Promise<FizgigInstances> {
    const instance = this.fizgigInstances.find((item) => item.id === instanceId);
    if (!instance) throw new Error('预览 Fizgig 实例不存在');
    if (input.name !== undefined) instance.name = input.name;
    if (input.url !== undefined) instance.url = input.url;
    if (input.proxy_token) instance.has_proxy_token = true;
    if (input.password) instance.has_password = true;
    if (input.launcher) instance.launcher = { ...instance.launcher, ...input.launcher };
    instance.updated = nowSeconds();
    return this.fizgigInstancePayload();
  }

  async deleteFizgigInstance(instanceId: string): Promise<FizgigInstances> {
    if (this.fizgigInstances.length <= 1) throw new Error('至少保留一个实例');
    this.fizgigInstances = this.fizgigInstances.filter((item) => item.id !== instanceId);
    if (this.fizgigActiveId === instanceId) this.fizgigActiveId = this.fizgigInstances[0].id;
    return this.fizgigInstancePayload();
  }

  async selectFizgigInstance(instanceId: string): Promise<FizgigInstances> {
    const instance = this.fizgigInstances.find((item) => item.id === instanceId);
    if (!instance) throw new Error('预览 Fizgig 实例不存在');
    this.fizgigActiveId = instanceId;
    this.fizgig.url = instance.url;
    this.fizgig.connected = true;
    this.fizgig.detail = 'Fizgig 已连接 · NVIDIA L4';
    return this.fizgigInstancePayload();
  }

  async testFizgigInstance(instanceId: string, _timeout?: number) {
    const instance = this.fizgigInstances.find((item) => item.id === instanceId);
    if (!instance) throw new Error('预览 Fizgig 实例不存在');
    return { reachable: true, url: instance.url, detail: 'Fizgig 可达 · NVIDIA L4（预览）' };
  }

  async getFizgigProcess(): Promise<FizgigProcessStatus> {
    return structuredClone(this.fizgigProcess);
  }

  async saveFizgigProcess(input: Partial<FizgigProcessConfig>): Promise<FizgigProcessStatus> {
    this.fizgigProcess = { ...this.fizgigProcess, ...input };
    return structuredClone(this.fizgigProcess);
  }

  async startFizgigProcess(): Promise<FizgigProcessStatus> {
    this.fizgigProcess = {
      ...this.fizgigProcess,
      phase: 'starting',
      detail: '正在启动 Fizgig 进程（预览）',
      error: '',
      logs: ['启动: ' + this.fizgigProcess.start_command],
    };
    window.setTimeout(() => {
      this.fizgigProcess = {
        ...this.fizgigProcess,
        phase: 'ready',
        detail: 'Fizgig 进程已就绪（预览）',
        ready_at: nowSeconds(),
        logs: [...this.fizgigProcess.logs, 'Fizgig 已响应'],
      };
    }, 900);
    return structuredClone(this.fizgigProcess);
  }

  async stopFizgigProcess(): Promise<FizgigProcessStatus> {
    this.fizgigProcess = {
      ...this.fizgigProcess,
      phase: 'stopping',
      detail: '正在停止 Fizgig 进程（预览）',
    };
    window.setTimeout(() => {
      this.fizgigProcess = {
        ...this.fizgigProcess,
        phase: 'stopped',
        detail: 'Fizgig 进程已停止（预览）',
        pid: null,
        stopped_at: nowSeconds(),
      };
    }, 700);
    return structuredClone(this.fizgigProcess);
  }

  async getModalRuntime(): Promise<ModalRuntimeStatus> {
    return structuredClone(this.modalRuntime);
  }

  async saveModalRuntime(input: ModalRuntimeInput): Promise<ModalRuntimeStatus> {
    const { fizgig_url: url, proxy_token: token, ...config } = input;
    this.modalRuntime = {
      ...this.modalRuntime,
      ...config,
      project_exists: Boolean(config.project_dir ?? this.modalRuntime.project_dir),
      app_file_exists: true,
      cli_found: true,
      configured: Boolean(config.project_dir ?? this.modalRuntime.project_dir),
      ...(url ? { fizgig_url: url } : {}),
      ...(token ? { has_proxy_token: true } : {}),
    };
    if (url) this.fizgig.url = url;
    if (token) this.fizgig.has_proxy_token = true;
    return structuredClone(this.modalRuntime);
  }

  async startModalRuntime(): Promise<ModalRuntimeStatus> {
    if (!this.modalRuntime.configured) throw new Error('Modal 启动配置不完整');
    this.modalRuntime = {
      ...this.modalRuntime,
      phase: 'deploying',
      detail: '正在部署 Modal 应用（预览）',
      error: '',
      owned: false,
      logs: ['部署 modal-fizgig · GPU L4->A10G', '正在构建镜像…'],
    };
    window.setTimeout(() => {
      this.modalRuntime = {
        ...this.modalRuntime,
        phase: 'starting_fizgig',
        detail: '正在启动 Fizgig GPU 容器（预览）',
        logs: [...this.modalRuntime.logs, 'Modal 部署完成', '正在唤醒 Fizgig…'],
      };
    }, 700);
    window.setTimeout(() => {
      this.modalRuntime = {
        ...this.modalRuntime,
        phase: 'ready',
        detail: 'Fizgig 已就绪 · NVIDIA L4（预览）',
        owned: true,
        ready_at: nowSeconds(),
        logs: [...this.modalRuntime.logs, 'Fizgig 已就绪 · NVIDIA L4'],
      };
    }, 1500);
    return structuredClone(this.modalRuntime);
  }

  async stopModalRuntime(): Promise<ModalRuntimeStatus> {
    this.modalRuntime = {
      ...this.modalRuntime,
      phase: 'stopping',
      detail: '正在停止 Modal 应用并释放 GPU（预览）',
      auto_stopped: false,
    };
    window.setTimeout(() => {
      this.modalRuntime = {
        ...this.modalRuntime,
        phase: 'stopped',
        owned: false,
        stopped_at: nowSeconds(),
        detail: 'Modal 应用已停止，GPU 资源已释放；Volume 中的模型和产物保留',
      };
    }, 550);
    return structuredClone(this.modalRuntime);
  }

  async getCaptionBackend(): Promise<CaptionBackendState> {
    return structuredClone(this.captionBackend);
  }

  async saveCaptionBackend(input: CaptionBackendInput): Promise<CaptionBackendState> {
    const next: CaptionBackendState = {
      ...this.captionBackend,
      backend: input.backend ?? this.captionBackend.backend,
      local: { ...this.captionBackend.local, ...(input.local ?? {}) },
      openai: { ...this.captionBackend.openai, ...(input.openai ?? {}) },
    };
    if (input.openai?.api_key) next.openai.has_api_key = true;
    next.status = {
      ...this.captionBackend.status,
      backend: next.backend,
      url: next.backend === 'openai' ? next.openai.base_url : `http://127.0.0.1:${next.local.port}/v1`,
      openai: next.openai,
    };
    this.captionBackend = next;
    return structuredClone(this.captionBackend);
  }

  async testCaptionBackend(): Promise<CaptionTestResult> {
    const url = this.captionBackend.backend === 'openai'
      ? this.captionBackend.openai.base_url
      : `http://127.0.0.1:${this.captionBackend.local.port}/v1`;
    return {
      reachable: Boolean(url), url, detail: url ? '预览：打标服务可达' : '还没有配置地址',
      model: this.captionBackend.backend === 'openai' ? this.captionBackend.openai.model : 'joycaption-preview',
      backend: this.captionBackend.backend,
    };
  }

  async startCaptionBackend(): Promise<CaptionBackendState> {
    this.captionBackend.status = {
      ...this.captionBackend.status,
      running: true,
      reachable: true,
      started_by_us: true,
      manual: true,
      detail: '预览：本地打标服务已启动',
    };
    return structuredClone(this.captionBackend);
  }

  async stopCaptionBackend(): Promise<CaptionStatus> {
    this.captionBackend.status = {
      ...this.captionBackend.status,
      running: false,
      reachable: false,
      started_by_us: false,
      manual: false,
      detail: '预览：本地打标服务已停止',
    };
    return structuredClone(this.captionBackend.status);
  }

  private modalInstances: ModalInstance[] = [{
    id: 'md_preview',
    name: 'Modal L4 · 生产',
    project_dir: '/Users/demo/Projects/modal-fizgig',
    app_file: 'app.py',
    cli_path: '',
    app_name: 'modal-fizgig',
    workspace_volume: 'modal-fizgig-workspace',
    profile: '',
    environment: '',
    gpu: 'L4->A10G',
    min_containers: 1,
    scaledown_seconds: 3600,
    prefetch_models: false,
    auto_proxy_token: true,
    auto_stop: true,
    stop_grace_seconds: 90,
    startup_timeout_seconds: 1200,
    created: 0, updated: 0,
  }];
  private modalActiveId = 'md_preview';

  private modalInstancePayload(): ModalInstances {
    return { active_id: this.modalActiveId, instances: structuredClone(this.modalInstances) };
  }

  async getModalInstances(): Promise<ModalInstances> {
    return this.modalInstancePayload();
  }

  async createModalInstance(input: ModalInstanceInput): Promise<ModalInstances> {
    const instance: ModalInstance = {
      ...structuredClone(this.modalInstances[0]),
      ...input,
      id: `md_preview_${this.modalInstances.length + 1}`,
      name: input.name || input.gpu || '新 Modal 实例',
      created: nowSeconds(), updated: nowSeconds(),
    };
    this.modalInstances = [...this.modalInstances, instance];
    this.modalActiveId = instance.id;
    return this.modalInstancePayload();
  }

  async updateModalInstance(instanceId: string, input: ModalInstanceInput): Promise<ModalInstances> {
    const instance = this.modalInstances.find((item) => item.id === instanceId);
    if (!instance) throw new Error('预览 Modal 实例不存在');
    Object.assign(instance, input, { updated: nowSeconds() });
    return this.modalInstancePayload();
  }

  async deleteModalInstance(instanceId: string): Promise<ModalInstances> {
    if (this.modalInstances.length <= 1) throw new Error('至少保留一个实例');
    this.modalInstances = this.modalInstances.filter((item) => item.id !== instanceId);
    if (this.modalActiveId === instanceId) this.modalActiveId = this.modalInstances[0].id;
    return this.modalInstancePayload();
  }

  async selectModalInstance(instanceId: string): Promise<ModalInstances> {
    if (!this.modalInstances.some((item) => item.id === instanceId)) {
      throw new Error('预览 Modal 实例不存在');
    }
    this.modalActiveId = instanceId;
    return this.modalInstancePayload();
  }

  async checkModalInstance(instanceId: string): Promise<ModalInstanceCheck> {
    const instance = this.modalInstances.find((item) => item.id === instanceId);
    if (!instance) throw new Error('预览 Modal 实例不存在');
    return {
      project_dir: instance.project_dir,
      app_file_resolved: `${instance.project_dir}/${instance.app_file}`,
      cli_resolved: `${instance.project_dir}/.venv/bin/modal`,
      cli_found: true,
      project_exists: true,
      app_file_exists: true,
      configured: true,
    };
  }

  private captionInstances: CaptionInstance[] = [{
    id: 'cap_preview',
    name: '内置 JoyCaption',
    backend: 'local',
    local: structuredClone(this.captionBackend.local),
    openai: structuredClone(this.captionBackend.openai),
    created: 0, updated: 0,
  }];
  private captionActiveId = 'cap_preview';

  private captionInstancePayload(): CaptionInstances {
    return {
      active_id: this.captionActiveId,
      instances: structuredClone(this.captionInstances),
    };
  }

  async getCaptionInstances(): Promise<CaptionInstances> {
    return this.captionInstancePayload();
  }

  async discoverCaptionModels(input: CaptionModelsInput): Promise<CaptionModelCatalog> {
    if (!input.provider_id && !input.base_url && !input.instance_id) {
      return {
        provider_id: '', models: [], status: 'error', source: 'manual',
        detail: '填写 Provider 或 Base URL 后再获取模型',
      };
    }
    const known = input.provider_id ? PREVIEW_MODELS[input.provider_id] : undefined;
    const models = known ? structuredClone(known) : [
      'gpt-4o-mini', 'qwen-vl-max', 'gemini-4-argon',
    ].map((id) => ({
      id, display_name: id, provider_id: input.provider_id || '', source: 'discovered' as const,
      available: true, verification: 'valid' as const, owned_by: 'preview',
    }));
    return {
      provider_id: input.provider_id || '', models, status: 'ok', detail: '',
      source: input.provider_id ? 'provider' : 'manual', fetched_at: nowSeconds(), cached: false,
    };
  }

  async createCaptionInstance(input: CaptionInstanceInput): Promise<CaptionInstances> {
    const base = structuredClone(this.captionInstances[0]);
    const instance: CaptionInstance = {
      ...base,
      backend: input.backend ?? base.backend,
      local: { ...base.local, ...(input.local ?? {}) },
      openai: {
        ...base.openai,
        ...(input.openai ?? {}),
        ...(input.openai?.api_key ? { has_api_key: true } : {}),
      },
      id: `cap_preview_${this.captionInstances.length + 1}`,
      name: input.name || (input.backend === 'openai' ? '云端 VLM' : '内置 JoyCaption'),
      created: nowSeconds(), updated: nowSeconds(),
    };
    this.captionInstances = [...this.captionInstances, instance];
    this.captionActiveId = instance.id;
    return this.captionInstancePayload();
  }

  async updateCaptionInstance(instanceId: string, input: CaptionInstanceInput): Promise<CaptionInstances> {
    const instance = this.captionInstances.find((item) => item.id === instanceId);
    if (!instance) throw new Error('预览打标实例不存在');
    if (input.name !== undefined) instance.name = input.name;
    if (input.backend) instance.backend = input.backend;
    if (input.local) instance.local = { ...instance.local, ...input.local };
    if (input.openai) {
      const { api_key: apiKey, ...rest } = input.openai;
      instance.openai = {
        ...instance.openai, ...rest,
        ...(apiKey ? { has_api_key: true } : {}),
      };
    }
    instance.updated = nowSeconds();
    if (instance.id === this.captionActiveId) {
      this.captionBackend = {
        ...this.captionBackend,
        backend: instance.backend,
        local: structuredClone(instance.local),
        openai: structuredClone(instance.openai),
      };
    }
    return this.captionInstancePayload();
  }

  async deleteCaptionInstance(instanceId: string): Promise<CaptionInstances> {
    if (this.captionInstances.length <= 1) throw new Error('至少保留一个实例');
    this.captionInstances = this.captionInstances.filter((item) => item.id !== instanceId);
    if (this.captionActiveId === instanceId) this.captionActiveId = this.captionInstances[0].id;
    return this.captionInstancePayload();
  }

  async selectCaptionInstance(instanceId: string): Promise<CaptionInstances> {
    const instance = this.captionInstances.find((item) => item.id === instanceId);
    if (!instance) throw new Error('预览打标实例不存在');
    this.captionActiveId = instanceId;
    this.captionBackend = {
      ...this.captionBackend,
      backend: instance.backend,
      local: structuredClone(instance.local),
      openai: structuredClone(instance.openai),
    };
    return this.captionInstancePayload();
  }

  async testCaptionInstance(instanceId: string): Promise<CaptionTestResult> {
    const instance = this.captionInstances.find((item) => item.id === instanceId);
    if (!instance) throw new Error('预览打标实例不存在');
    const url = instance.backend === 'openai'
      ? instance.openai.base_url
      : `http://127.0.0.1:${instance.local.port}/v1`;
    return {
      reachable: Boolean(url),
      url,
      detail: url ? '预览：打标服务可达' : '还没有配置地址',
      model: instance.backend === 'openai' ? instance.openai.model : 'joycaption-preview',
      backend: instance.backend,
    };
  }

  async listWorkflows(): Promise<Workflow[]> {
    return structuredClone(this.workflows);
  }

  async getWorkflow(workflowId: string): Promise<Workflow> {
    const workflow = this.workflows.find((item) => item.id === workflowId);
    if (!workflow) throw new Error('预览工作流不存在');
    return structuredClone(workflow);
  }

  async startWorkflow(input: WorkflowStartInput): Promise<Workflow> {
    const workflow = makeWorkflow(
      `wf_preview_${Date.now()}`, input.name, input.confirm_spend ? 'running' : 'waiting_spend', {
        ...(input.mode === 'collect'
          ? { collect: ['done', '采集任务已创建'], review: ['waiting', '等待人工审核', 'review'] }
          : { collect: ['skipped', '使用已有数据集'] }),
        ...(!input.mode || input.mode === 'existing'
          ? { review: ['skipped', '已审核'], dataset: ['done', '数据准备完成'] } : {}),
        ...(!input.confirm_spend ? { modal: ['waiting', '需要确认启动付费 GPU', 'spend'] } : {}),
      } as Partial<Record<WorkflowStepKey, [WorkflowStepStatus, string, string?]>>,
      nowSeconds(), [], '',
    );
    this.workflows.unshift(workflow);
    return structuredClone(workflow);
  }

  async resumeWorkflow(workflowId: string, confirmSpend = false): Promise<Workflow> {
    const workflow = this.workflows.find((item) => item.id === workflowId);
    if (!workflow) throw new Error('预览工作流不存在');
    if (workflow.status === 'waiting_spend' && confirmSpend) {
      workflow.status = 'running';
      const modal = workflow.steps.find((step) => step.key === 'modal');
      if (modal) { modal.status = 'running'; modal.detail = '正在启动 Modal 与 Fizgig'; }
    } else if (workflow.status === 'waiting_review') {
      workflow.status = 'running';
    }
    return structuredClone(workflow);
  }

  async approveWorkflowTest(workflowId: string): Promise<Workflow> {
    const workflow = this.workflows.find((item) => item.id === workflowId);
    if (!workflow) throw new Error('预览工作流不存在');
    workflow.status = 'running';
    const approval = workflow.steps.find((step) => step.key === 'test_approval');
    const formal = workflow.steps.find((step) => step.key === 'formal_train');
    if (approval) { approval.status = 'done'; approval.detail = '测试已通过'; }
    if (formal) { formal.status = 'running'; formal.detail = '正式高分辨率训练中'; }
    return structuredClone(workflow);
  }

  async cancelWorkflow(workflowId: string): Promise<Workflow> {
    const workflow = this.workflows.find((item) => item.id === workflowId);
    if (!workflow) throw new Error('预览工作流不存在');
    workflow.status = 'canceled';
    return structuredClone(workflow);
  }

  async retryWorkflow(workflowId: string): Promise<Workflow> {
    const workflow = this.workflows.find((item) => item.id === workflowId);
    if (!workflow) throw new Error('预览工作流不存在');
    const failed = workflow.steps.find((step) => step.status === 'failed');
    if (failed) { failed.status = 'running'; failed.detail = '正在重试'; failed.action = ''; }
    workflow.status = 'running';
    workflow.error = '';
    return structuredClone(workflow);
  }

  async releaseWorkflowGate(workflowId: string, nodeId: string,
                            decision: 'approve' | 'reject' = 'approve'): Promise<Workflow> {
    const workflow = this.workflows.find((item) => item.id === workflowId);
    if (!workflow) throw new Error('预览工作流不存在');
    const node = workflow.nodes?.find((item) => item.id === nodeId);
    if (!node) throw new Error('预览节点不存在');
    if (decision === 'reject') {
      node.status = 'failed';
      node.error = '用户拒绝了节点门禁';
      workflow.status = 'failed';
    } else {
      node.gate_approved = node.gate;
      node.gate = '';
      node.status = 'pending';
      workflow.status = 'running';
    }
    return structuredClone(workflow);
  }

  async retryWorkflowNode(workflowId: string, nodeId: string): Promise<Workflow> {
    const workflow = this.workflows.find((item) => item.id === workflowId);
    if (!workflow) throw new Error('预览工作流不存在');
    const node = workflow.nodes?.find((item) => item.id === nodeId);
    if (!node) throw new Error('预览节点不存在');
    node.status = 'pending';
    node.error = '';
    workflow.status = 'running';
    return structuredClone(workflow);
  }

  async uploadFizgigDataset(name: string) {
    const current = this.fizgig.datasets?.datasets ?? [];
    if (!current.some((dataset) => dataset.name === name)) {
      current.push({
        name, path: `/mnt/fizgig/datasets/${name}`, pictures: 18, clips: 0, songs: 0,
        captioned: 18, time: nowSeconds(),
      });
      this.fizgig.datasets = { ...(this.fizgig.datasets || { root: '/mnt/fizgig/datasets' }), datasets: current, total: current.length };
    }
    return { ok: true, name, folder: `/mnt/fizgig/datasets/${name}` };
  }

  async startFizgigTraining(input: FizgigTrainInput): Promise<FizgigTrainResult> {
    await this.uploadFizgigDataset(input.name);
    const family = input.family || this.fizgig.family;
    const lora = input.lora_name || this.fizgig.lora_name || input.name;
    const run = {
      state: 'running', stage: 'Training', lora, family,
      image_folder: `/mnt/fizgig/datasets/${input.name}`, running: true,
      progress: {
        epoch: 1, total_epochs: input.epochs || this.fizgig.epochs, step: 12,
        total_steps: 960, percent: 1.25, speed: '13.2s/it', loss: '0.54', eta: '3h 18m',
        note: '',
      },
    };
    this.fizgig.run = run;
    const outputs = this.fizgig.outputs?.runs ?? [];
    if (!outputs.some((item) => item.name === lora)) {
      outputs.unshift({
        name: lora, folder: '/mnt/fizgig/output_loras', samples: 0, time: nowSeconds(),
        files: [{
          name: `${lora}.safetensors`, path: `/mnt/fizgig/output_loras/${lora}.safetensors`,
          size: 48_000_000, epoch: null, kind: 'lora',
          download: 'data:text/plain,preview-lora',
        }],
      });
      this.fizgig.outputs = { ...(this.fizgig.outputs || { folders: [] }), runs: outputs };
    }
    window.setTimeout(() => {
      if (this.fizgig.run?.running) {
        this.fizgig.run = {
          ...this.fizgig.run,
          progress: { ...(this.fizgig.run.progress || {}), epoch: 3, step: 240, percent: 25, loss: '0.47' },
        };
      }
    }, 1600);
    return { ok: true, family, run, warnings: [], uploaded: { folder: `/mnt/fizgig/datasets/${input.name}` } };
  }

  async getFizgigRun(since = 0) {
    return { run: structuredClone(this.fizgig.run), logs: [], next: since };
  }

  async stopFizgigTraining() {
    if (this.fizgig.run) this.fizgig.run = { ...this.fizgig.run, state: 'stopped', running: false };
  }

  async getFizgigOutputs(): Promise<{ runs: FizgigOutputRun[]; folders: string[] }> {
    const outputs = this.fizgig.outputs ?? { runs: [], folders: [] };
    return structuredClone(outputs);
  }

  fizgigDownloadUrl(path: string) {
    return `data:text/plain;charset=utf-8,${encodeURIComponent(`preview checkpoint: ${path}`)}`;
  }

  private queueSummary(): TrainingQueueSummary {
    const jobs = structuredClone([...this.trainingQueue].sort((a, b) => a.created - b.created));
    const counts: TrainingQueueSummary['counts'] = {};
    for (const job of jobs) counts[job.status] = (counts[job.status] || 0) + 1;
    const active = jobs.find((job) => ['uploading', 'starting', 'running'].includes(job.status)) ?? null;
    return { jobs, counts, active };
  }

  async getTrainingQueue(): Promise<TrainingQueueSummary> {
    return this.queueSummary();
  }

  async generateSamplePrompts(input: SamplePromptsInput): Promise<SamplePromptResult> {
    await new Promise((resolve) => window.setTimeout(resolve, 450));
    const summary = this.summary(input.dataset);
    const trigger = input.trigger?.trim() || summary.trigger || input.dataset;
    const scenes = [
      'portrait in soft window light',
      'full body on a rooftop at dusk',
      'close-up, laughing in the rain',
      'sitting in a sunlit cafe, candid',
      'dramatic rim light against a dark studio backdrop',
      'wide shot in a neon-lit street at night',
      'three-quarter view, gentle breeze, cherry blossoms',
      'cinematic still, shallow depth of field',
    ];
    const count = Math.max(1, Math.min(8, input.count || 4));
    const prompts = Array.from({ length: count }, (_, index) => {
      const scene = index === 0 && input.direction?.trim()
        ? input.direction.trim()
        : scenes[index % scenes.length];
      return `${trigger}, ${scene}`;
    });
    return {
      prompts,
      dataset: input.dataset,
      trigger,
      provider_id: 'preview',
      model_id: 'design-preview',
    };
  }

  async enqueueTraining(input: TrainingEnqueueInput): Promise<TrainingQueueSummary> {
    const strategy = input.strategy || 'test';
    const target = input.lora_name || input.name;
    const test = strategy === 'test';
    const formalEpochs = input.epochs || 12;
    const formalMegapixels = input.megapixels || '1.0';
    const id = `tq_preview_${Date.now()}`;
    const prompts = input.sample_prompts?.length
      ? [...input.sample_prompts]
      : (input.sample_prompt || this.fizgig.sample_prompt)
        .split('\n').map((line) => line.trim()).filter(Boolean);
    const job: TrainingQueueJob = {
      id, name: input.name, strategy, status: test ? 'running' : 'queued',
      family: input.family || this.fizgig.family,
      target_lora: target,
      lora_name: test ? `${target}_test` : target,
      epochs: test ? (input.test_epochs || 2) : formalEpochs,
      megapixels: test ? (input.test_megapixels || '0.25') : formalMegapixels,
      formal_epochs: input.formal_epochs || formalEpochs,
      formal_megapixels: input.formal_megapixels || formalMegapixels,
      preset: input.preset || this.fizgig.preset,
      sample_prompt: prompts.join('\n'),
      sample_prompts: prompts,
      force: Boolean(input.force), created: nowSeconds(), started: nowSeconds(), ended: null,
      error: '', warnings: [], problems: [], progress: { epoch: 1, total_epochs: test ? 2 : formalEpochs, percent: 8 },
      run: { state: 'running', lora: test ? `${target}_test` : target }, samples: [],
    };
    this.trainingQueue.push(job);
    if (test) {
      window.setTimeout(() => {
        const current = this.trainingQueue.find((entry) => entry.id === id);
        if (!current || current.status !== 'running') return;
        current.status = 'waiting_approval';
        current.progress = { epoch: 2, total_epochs: 2, percent: 100 };
        current.ended = nowSeconds();
        current.run = { state: 'completed', lora: current.lora_name };
        current.samples = [0, 1, 2].map((index) => ({
          name: `${current.lora_name}_e000002_0${index + 1}.jpg`,
          path: `/out/sample/${current.lora_name}-${index + 1}.jpg`,
          epoch: 2, time: nowSeconds() - index * 10,
          prompt: current.sample_prompts?.[0] || current.sample_prompt,
        }));
      }, 1200);
    }
    return this.queueSummary();
  }

  async approveTraining(jobId: string, input: TrainingApproveInput = {}): Promise<TrainingQueueSummary> {
    const test = this.trainingQueue.find((job) => job.id === jobId);
    if (test && test.status === 'waiting_approval') {
      test.status = 'approved';
      const formal: TrainingQueueJob = {
        id: `tq_preview_${Date.now()}`,
        name: test.name, strategy: 'formal', status: 'queued',
        family: test.family, target_lora: test.target_lora, lora_name: test.target_lora,
        epochs: input.epochs || test.formal_epochs,
        megapixels: input.megapixels || test.formal_megapixels,
        formal_epochs: test.formal_epochs, formal_megapixels: test.formal_megapixels,
        preset: test.preset, sample_prompt: test.sample_prompt,
        sample_prompts: test.sample_prompts ? [...test.sample_prompts] : undefined,
        force: false,
        created: nowSeconds(), started: null, ended: null, error: '', warnings: [], problems: [],
        progress: null, run: { state: 'idle' }, samples: [], parent_test: test.id,
      };
      test.approved_job = formal.id;
      this.trainingQueue.push(formal);
    }
    return this.queueSummary();
  }

  async continueTraining(jobId: string, input: TrainingContinueInput): Promise<TrainingQueueSummary> {
    const parent = this.trainingQueue.find((job) => job.id === jobId);
    if (!parent) throw new Error('训练队列项不存在');
    if (parent.strategy === 'test') throw new Error('测试任务不能续训');
    const target = Math.max(1, Number(input.target_epochs) || 0);
    if (target < parent.epochs) throw new Error(`续训目标不能小于当前 ${parent.epochs} epochs`);
    if (input.mode === 'now' && ['uploading', 'starting', 'running'].includes(parent.status)) {
      if (!input.confirm_stop) throw new Error('立即续训需要确认停止当前任务');
      parent.status = 'stopped';
      parent.ended = nowSeconds();
    }
    const child: TrainingQueueJob = {
      ...parent,
      id: `tq_preview_${Date.now()}`,
      strategy: 'continue',
      status: 'queued',
      epochs: target,
      formal_epochs: target,
      target_epochs: target,
      continue_mode: input.mode || 'after_current',
      parent_job: parent.id,
      parent_test: null,
      created: nowSeconds(),
      started: null,
      ended: null,
      error: '',
      waiting_for_runtime: false,
      warnings: [],
      problems: [],
      progress: null,
      run: { state: 'idle' },
      samples: [],
    };
    this.trainingQueue.push(child);
    return this.queueSummary();
  }

  async stopTraining(jobId: string): Promise<TrainingQueueSummary> {
    const job = this.trainingQueue.find((entry) => entry.id === jobId);
    if (job) {
      job.status = 'stopped';
      job.ended = nowSeconds();
    }
    return this.queueSummary();
  }

  async retryTraining(jobId: string): Promise<TrainingQueueSummary> {
    const job = this.trainingQueue.find((entry) => entry.id === jobId);
    if (job) {
      job.status = 'queued';
      job.error = '';
      job.progress = null;
      job.run = { state: 'idle' };
      job.ended = null;
    }
    return this.queueSummary();
  }

  async removeTraining(jobId: string): Promise<TrainingQueueSummary> {
    this.trainingQueue = this.trainingQueue.filter((entry) => entry.id !== jobId);
    return this.queueSummary();
  }

  async getTrainingSamples(jobId: string): Promise<{ job_id: string; items: TrainingSample[] }> {
    const job = this.trainingQueue.find((entry) => entry.id === jobId);
    return {
      job_id: jobId,
      items: (job?.samples || []).map((sample) => ({
        ...sample,
        url: this.trainingSampleUrl(jobId, sample.path),
      })),
    };
  }


  trainingSampleUrl(jobId: string, path: string) {
    const index = Math.abs([...(`${jobId}${path}`)].reduce((sum, char) => sum + char.charCodeAt(0), 0));
    return makeImage(index % 48);
  }

  openAgentStream(sessionId: string, handlers: AgentStreamHandlers): JobStream {
    const listener = (event: AgentStreamEvent) => handlers.onEvent(event);
    const set = this.agentSubscribers.get(sessionId) || new Set();
    set.add(listener);
    this.agentSubscribers.set(sessionId, set);
    handlers.onState?.('open');
    const session = this.agentSessions.get(sessionId);
    if (session) handlers.onEvent({ type: 'session', session: structuredClone(session) });
    return {
      close() {
        set.delete(listener);
        handlers.onState?.('closed');
      },
    };
  }

  openJobStream(jobId: string, handlers: JobStreamHandlers): JobStream {
    const timers: number[] = [];
    const events: JobEvent[] = [];
    const emit = (event: JobEvent) => {
      events.push(event);
      this.recentEvents.set(jobId, events.slice(-100));
      handlers.onEvent(event);
    };
    handlers.onState?.('open');
    if (jobId === 'preview-review') return { close: () => handlers.onState?.('closed') };
    const job = this.jobs.find((entry) => entry.id === jobId);
    if (!job) return { close: () => handlers.onState?.('closed') };
    if (job.kind === 'pipeline' || job.kind === 'topup') {
      timers.push(window.setTimeout(() => emit({ type: 'log', message: '从 2 个数据源并行抓取…' }), 180));
      timers.push(window.setTimeout(() => emit({ type: 'progress', stage: 'fetch', progress: 0.14 }), 520));
      timers.push(window.setTimeout(() => {
        job.status = 'review'; job.progress = 0.3; job.stage = 'fetch';
        this.review.job_id = jobId;
        emit({ type: 'review_needed', count: this.review.items.length, round: this.review.round, upscale: true, message: `抓取完成，${this.review.items.length} 张待审核` });
      }, 1200));
    } else if (job.kind === 'caption') {
      timers.push(window.setTimeout(() => emit({ type: 'log', message: 'JoyCaption 已就绪，开始逐张描述…' }), 160));
      [0.22, 0.48, 0.74].forEach((progress, index) => timers.push(window.setTimeout(() => emit({ type: 'progress', stage: 'caption', progress }), 500 + index * 550)));
      timers.push(window.setTimeout(() => { job.status = 'done'; job.progress = 1; emit({ type: 'done', message: '打标完成（预览）' }); }, 2300));
    } else if (job.kind === 'upscale') {
      const items = this.itemsByProject[job.name] ?? [];
      timers.push(window.setTimeout(() => emit({
        type: 'upscale_start', total: Math.min(6, items.length), dataset: job.name,
        message: 'ComfyUI 已接受放大批次…',
      }), 180));
      [0.3, 0.62, 0.9].forEach((progress, index) => timers.push(window.setTimeout(() => emit({ type: 'progress', stage: 'upscale', progress }), 500 + index * 500)));
      items.slice(0, 3).forEach((item, index) => timers.push(window.setTimeout(() => emit({
        type: 'upscale_image', done: index + 1, total: Math.min(6, items.length),
        file: item.file, status: 'ok', url: item.url, size: [1536, 1536],
        seconds: 12.4 + index, v: Date.now(),
      }), 700 + index * 420)));
      timers.push(window.setTimeout(() => { job.status = 'done'; job.progress = 1; emit({ type: 'done', message: '放大完成（预览）' }); }, 2100));
    }
    return { close() { timers.forEach((timer) => window.clearTimeout(timer)); handlers.onState?.('closed'); } };
  }
}

export function createPreviewDataSource() {
  return new PreviewDataSource();
}
