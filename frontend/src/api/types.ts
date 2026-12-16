export type JobStatus = 'queued' | 'running' | 'review' | 'done' | 'error' | 'canceled';
export type JobKind = 'pipeline' | 'topup' | 'recover' | 'caption' | 'i2i_caption' | 'upscale';
export type JobStage = 'fetch' | 'upscale' | 'crop' | 'caption' | 'build';
export type ProjectStage = 'start' | 'pairs' | 'curate' | 'upscale' | 'crop' | 'caption' | 'package' | 'train';
export type WorkspaceStage = 'library' | 'collect' | 'queue' | 'agent' | 'workflows' | 'runtimes' | 'settings' | ProjectStage;

export interface DatasetSummary {
  name: string;
  type?: 't2i' | 'i2i';
  scheme?: string;
  series?: string;
  images: number;
  captioned: number;
  trigger: string;
  cover: string;
  built: boolean;
  has_raw: boolean;
  mtime: number;
  live?: boolean;
  kind?: JobKind;
  stage?: JobStage;
  stage_status?: 'running' | 'review';
  progress?: number;
  dormant?: boolean;
  parked?: boolean;
  orphan?: boolean;
  note?: string;
  hr_src?: number;
  hr?: number;
  crop_done?: boolean;
  reviewed?: boolean;
  needs_rebuild?: boolean;
  stale?: boolean;
  stale_reason?: string;
  pending_count?: number;
  pending_sync?: PendingSync;
  empty?: boolean;
  /** No upscale work left: nothing below the target, or every gated file has pixels. */
  upscale_done?: boolean;
  i2i?: I2iState | null;
  edit_instruction?: string;
}

export interface I2iSideImage {
  file: string;
  width: number;
  height: number;
}

export interface I2iPairCaptionInput {
  start_caption?: string;
  end_caption?: string;
  instruction?: string;
}

export interface I2iPair {
  id: string;
  start: string;
  end: string;
  start_width: number;
  start_height: number;
  end_width: number;
  end_height: number;
  start_caption?: string;
  end_caption?: string;
  start_instruction?: string;
  end_instruction?: string;
  instruction?: string;
  start_captioned?: boolean;
  end_captioned?: boolean;
  created?: number;
}

export interface I2iSideState {
  total: number;
  available: I2iSideImage[];
  paired: number;
  finalized: number;
  captioned: number;
}

export interface I2iState {
  type: 'i2i';
  trigger: string;
  edit_instruction: string;
  caption_mode: string;
  instruction_mode?: boolean;
  sides: { start: I2iSideState; end: I2iSideState };
  pairs: I2iPair[];
  finalized: boolean;
}

export interface I2iImportResult {
  ok: boolean;
  side: 'start' | 'end';
  imported: string[];
  skipped: Record<string, number>;
  errors: Array<{ file: string; error: string }>;
  i2i: I2iState;
}

export interface I2iFromCollectionsInput {
  name: string;
  start: string;
  end: string;
  trigger?: string;
  series?: string;
  edit_instruction?: string;
  caption_mode?: string;
}

export interface DatasetItem {
  file: string;
  url: string;
  caption: string;
  captioned: boolean;
  tags: string[];
  width?: number;
  height?: number;
  src?: string | null;
  size?: [number, number] | null;
  built?: boolean;
  effective_variant?: 'hr' | 'norm' | 'src';
  effective_width?: number;
  effective_height?: number;
  effective_url?: string;
  stale?: boolean;
}

export interface PendingSync {
  count: number;
  files: string[];
}

export interface DatasetSyncResult {
  ok: boolean;
  appended: DatasetItem[];
  appended_count: number;
  counts: { images: number; captioned: number; uncaptioned: number };
  images: number;
  captioned: number;
  uncaptioned: number;
  pending_sync: PendingSync;
  last_sync?: string;
}

export interface DatasetDetail {
  name: string;
  type?: 't2i' | 'i2i';
  scheme?: string;
  series?: string;
  items: DatasetItem[];
  trigger: string;
  pending_sync?: PendingSync;
  last_sync?: string;
  built?: boolean;
  has_raw: boolean;
  recoverable?: boolean;
  preset?: string;
  cfg?: Partial<JobConfig> | null;
  live?: boolean;
  stage?: JobStage;
  progress?: number;
  mtime?: number;
  hr_src?: number;
  hr?: number;
  crop_done?: boolean;
  reviewed?: boolean;
  upscale_done?: boolean;
  needs_rebuild?: boolean;
  stale?: boolean;
  stale_reason?: string;
  missing_from_raw?: string[];
  rejected_raw?: string[];
  pending_count?: number;
  i2i?: I2iState | null;
  edit_instruction?: string;
  caption_mode?: string;
  info?: Record<string, unknown>;
  empty?: boolean;
}

export interface DatasetConfigInput {
  name?: string;
  trigger?: string;
  scheme?: string;
  series?: string;
  edit_instruction?: string;
  caption_mode?: string;
}

export interface DatasetConfigResult {
  ok: boolean;
  old_name: string;
  name: string;
  trigger: string;
  scheme?: string;
  series?: string;
  series_changed?: boolean;
  scheme_changed?: boolean;
  recaption_required?: boolean;
  renamed: boolean;
  trigger_changed: boolean;
  captions_updated: number;
  queue_jobs_updated: number;
}

export interface SourceSpec {
  name: string;
  tags: string;
}

export interface JobConfig {
  name: string;
  sources: SourceSpec[];
  limit: number;
  ratings: string;
  min_size: number;
  mode: CaptionMode;
  trigger: string;
  scheme?: string;
  safe: string;
  preset: string;
  upscale: boolean;
}

export interface JobSummary {
  id: string;
  name: string;
  status: JobStatus;
  stage: JobStage;
  progress: number;
  kind: JobKind;
  error?: string;
  parked?: boolean;
  dormant?: boolean;
  crop_done?: boolean;
  cfg?: JobConfig | null;
}

export interface JobEvent {
  ts?: number;
  type: string;
  message?: string;
  count?: number;
  round?: number;
  upscale?: boolean;
  approved?: number;
  rejected?: number;
  [key: string]: unknown;
}

export interface JobSnapshot {
  id: string;
  status: JobStatus;
  stage: JobStage;
  progress: number;
  kind: JobKind;
  error: string;
  crop_done: boolean;
  cfg: JobConfig | null;
  events: JobEvent[];
  next: number;
}

export interface ReviewItem {
  file: string;
  url: string;
  media: 'image' | 'video';
  source: string;
  width: number;
  height: number;
  cropped: boolean;
  src_size: [number, number] | null;
  rating: string;
  tags: string[];
}

export interface ReviewSession {
  job_id: string;
  status: JobStatus;
  round: number;
  can_refetch: boolean;
  items: ReviewItem[];
  crop_done: boolean;
  preset: string;
  upscale: boolean;
  rejected: string[];
}

export interface ReviewFolder {
  id: string;
  name: string;
  created_at: string;
  updated_at: string;
}

export interface ReviewFoldersState {
  schema: number;
  dataset: string;
  revision: number;
  updated_at: string;
  /** Synthetic bucket; it is never stored as a folder id. */
  unfiled_id: 'unfiled';
  folders: ReviewFolder[];
  assignments: Record<string, string>;
  degraded: boolean;
}

export interface ReviewFolderMoveResult extends ReviewFoldersState {
  moved: string[];
}

export interface ReviewExportDirectoryResult {
  ok: boolean;
  kind: 'directory';
  path: string;
  manifest: string;
  count: number;
  size: number;
  files: string[];
}

export interface ReviewDuplicateResult {
  ok: boolean;
  source: string;
  item: ReviewItem;
  dataset_item?: DatasetItem | null;
}

export interface DatasetDuplicateResult {
  ok: boolean;
  source: string;
  item: DatasetItem;
}

export interface Preset {
  id: string;
  label: string;
  resolution: number;
  bucket_min: number;
  bucket_max: number;
  bucket_steps: number;
  upscale_short_edge: number;
  note: string;
}

export interface PresetResponse {
  default: string;
  presets: Preset[];
}

export interface DatasetScheme {
  id: string;
  label: string;
  english_label: string;
  description: string;
  trigger_policy: 'required' | 'optional' | 'none';
  trigger_hint: string;
  uses_trigger: boolean;
  images: { min: number; target: number; max: number };
  steps: {
    mode: 'linear' | 'sqrt';
    per_image: number;
    min: number;
    max: number;
    checkpoint_every: number;
  };
  training: { rank: number; alpha: number; hint: string };
}

export interface SchemeResponse {
  default: string;
  schemes: DatasetScheme[];
}

export interface ComfyStatus {
  reachable: boolean;
  detail: string;
}

/** Facts about the running Studio process (``GET /api/version``). */
export interface ServerInfo {
  version: string;
  pid?: number;
  started_at?: number;
  uptime_seconds?: number;
  code_mtime?: number;
  /** The process started before the newest source file was written. */
  stale?: boolean;
  reload?: boolean;
  root?: string;
}

export interface RestartServerResult {
  ok: boolean;
  restarting?: boolean;
  pid?: number;
  error?: string;
}

export interface UpscaleStatus {
  name: string;
  preset: string;
  summary?: Record<string, unknown>;
  hr_files: number;
  hr_src_files?: number;
  /** Which directory the produced files live in; old collections only have `_hr`. */
  hr_variant?: 'hr_src' | 'hr';
  crop_done?: boolean;
  total: number;
  needed: number;
  pending: number;
  files: string[];
  failures: Array<{ file: string; error: string }>;
}

export interface CropItem {
  file: string;
  source_url: string;
  url: string;
  final_url: string;
  source_variant: 'hr_src' | 'norm' | 'src' | 'legacy_hr';
  source_size: [number, number];
  width: number;
  height: number;
  cropped: boolean;
  skipped: boolean;
  has_final: boolean;
  cropV: number;
  upscale_pending?: boolean;
  upscale_target?: number | null;
  cropable?: boolean;
}

export interface CropStatus {
  name: string;
  done: boolean;
  total: number;
  cropped: number;
  skipped: number;
  preset: string;
  preset_label: string;
  upscale_needed: number;
  items: CropItem[];
}

export interface ComfyUIConfig {
  url: string;
  workflow: string;
  color_correction: string;
  max_short_edge: number;
  max_resolution: number;
  has_proxy_token: boolean;
  active_id: string;
  instances: ComfyInstance[];
}

export interface ComfyInstance {
  id: string;
  name: string;
  url: string;
  has_proxy_token: boolean;
  workflow: string;
  color_correction: string;
  max_short_edge: number;
  max_resolution: number;
  created: number;
  updated: number;
}

export interface ComfyInstanceInput {
  name?: string;
  url?: string;
  proxy_token?: string | null;
  workflow?: string;
  color_correction?: string;
  max_short_edge?: number;
  max_resolution?: number;
}

export interface FizgigConnection {
  url: string;
  has_proxy_token: boolean;
  family: string;
  preset: string;
  epochs: number;
  megapixels: string;
  lora_name: string;
  sample_prompt: string;
  sample_prompts?: string[];
  active_id?: string;
  instances?: FizgigInstance[];
}

export interface FizgigInstance {
  id: string;
  name: string;
  url: string;
  has_proxy_token: boolean;
  has_password: boolean;
  launcher: FizgigProcessConfig;
  created: number;
  updated: number;
}

export interface FizgigInstanceInput {
  name?: string;
  url?: string;
  proxy_token?: string | null;
  password?: string | null;
  launcher?: Partial<FizgigProcessConfig>;
}

export interface FizgigInstances {
  active_id: string;
  instances: FizgigInstance[];
}

export interface FizgigFormRow {
  key?: string;
  label?: string;
  kind?: string;
  default?: unknown;
}

export interface FizgigSchemaFamily {
  key: string;
  display_name?: string;
  gui_label?: string;
  media?: string[];
  is_refmod?: boolean;
  edit_training?: boolean;
  presets?: Array<{ name: string; values: Record<string, unknown> }>;
  form?: { sections?: Array<{ title?: string; rows?: FizgigFormRow[] }> };
}

export interface FizgigSchema {
  families: FizgigSchemaFamily[];
  order: string[];
}

export interface FizgigDataset {
  name: string;
  path: string;
  pictures: number;
  clips: number;
  songs: number;
  captioned: number;
  time?: number;
  sub_items?: number;
}

export interface FizgigRunProgress {
  epoch?: number | null;
  total_epochs?: number | null;
  step?: number;
  total_steps?: number;
  percent?: number;
  speed?: string;
  loss?: string;
  eta?: string;
  lr?: string;
  note?: string;
}

export interface FizgigRun {
  state: string;
  stage?: string;
  lora?: string;
  family?: string;
  image_folder?: string;
  output_dir?: string;
  running?: boolean;
  progress?: FizgigRunProgress | null;
  error?: string;
  history_id?: string;
  started_at?: number | null;
  training_at?: number | null;
  ended_at?: number | null;
  values?: Record<string, unknown>;
}

export interface FizgigOutputFile {
  name: string;
  path: string;
  size: number;
  epoch?: number | null;
  kind?: string;
  download?: string;
}

export interface FizgigOutputRun {
  name: string;
  folder: string;
  files: FizgigOutputFile[];
  samples?: number;
  time?: number;
}

export interface FizgigState extends FizgigConnection {
  connected: boolean;
  detail: string;
  schema?: FizgigSchema;
  stats?: { device_name?: string; vram?: number[]; ram?: number[]; vram_peak?: number };
  run?: FizgigRun;
  datasets?: { root: string; datasets: FizgigDataset[]; total?: number };
  outputs?: { runs: FizgigOutputRun[]; folders: string[] };
}

export interface FizgigConnectionInput {
  url?: string;
  proxy_token?: string;
  family?: string;
  preset?: string;
  epochs?: number;
  megapixels?: string;
  lora_name?: string;
  sample_prompt?: string;
  sample_prompts?: string[];
}

export interface FizgigProcessConfig {
  host: string;
  workdir: string;
  start_command: string;
  stop_command: string;
  health_url: string;
  startup_timeout_seconds: number;
  stop_timeout_seconds: number;
}

export type FizgigProcessPhase = 'stopped' | 'starting' | 'ready' | 'stopping' | 'error';

export interface FizgigProcessStatus extends FizgigProcessConfig {
  phase: FizgigProcessPhase;
  detail: string;
  error: string;
  logs: string[];
  pid?: number | null;
  started_at?: number | null;
  ready_at?: number | null;
  stopped_at?: number | null;
}

export interface CaptionLocalConfig {
  models_dir: string;
  model_file: string;
  mmproj_file: string;
  port: number;
  llama_server: string;
}

export interface CaptionOpenAIConfig {
  base_url: string;
  model: string;
  has_api_key: boolean;
  provider_id: string;
  max_tokens: number;
  timeout: number;
  temperature: number;
  top_p: number;
}

export interface CaptionBackendConfig {
  backend: 'local' | 'openai';
  local: CaptionLocalConfig;
  openai: CaptionOpenAIConfig;
}

export interface CaptionStatus {
  backend: 'local' | 'openai';
  url: string;
  running: boolean;
  started_by_us: boolean;
  reachable: boolean;
  detail: string;
  port: number;
  models_dir: string;
  models: string[];
  llama_server: string;
  refcount: number;
  manual: boolean;
  openai: CaptionOpenAIConfig;
}

export interface CaptionBackendState extends CaptionBackendConfig {
  status: CaptionStatus;
}

export interface CaptionModelsInput {
  provider_id?: string;
  instance_id?: string;
  base_url?: string;
  api_key?: string;
  refresh?: boolean;
}

export interface CaptionModelCatalog {
  provider_id: string;
  models: ModelInfo[];
  status: 'ok' | 'error' | 'stale';
  detail: string;
  source: 'provider' | 'manual';
  fetched_at?: number | null;
  cached?: boolean;
}

export interface CaptionBackendInput {
  backend?: 'local' | 'openai';
  local?: Partial<CaptionLocalConfig>;
  openai?: Partial<Omit<CaptionOpenAIConfig, 'has_api_key'>> & { api_key?: string };
}

export interface CaptionTestResult {
  reachable: boolean;
  url: string;
  detail: string;
  model?: string | null;
  backend: 'local' | 'openai';
}

export interface CaptionInstance extends CaptionBackendConfig {
  id: string;
  name: string;
  created: number;
  updated: number;
}

export interface CaptionInstanceInput {
  name?: string;
  backend?: 'local' | 'openai';
  local?: Partial<CaptionLocalConfig>;
  openai?: Partial<Omit<CaptionOpenAIConfig, 'has_api_key'>> & { api_key?: string };
}

export interface CaptionInstances {
  active_id: string;
  instances: CaptionInstance[];
}

export interface FizgigTrainInput {
  name: string;
  family?: string;
  lora_name?: string;
  epochs?: number;
  megapixels?: string;
  preset?: string;
  sample_prompt?: string;
  sample_prompts?: string[];
  upload?: boolean;
  force?: boolean;
  overrides?: Record<string, unknown>;
}

export interface FizgigTrainResult {
  ok: boolean;
  error?: string;
  warnings?: string[];
  problems?: string[];
  uploaded?: { folder?: string; dataset?: FizgigDataset; files?: string[] } | null;
  dataset?: FizgigDataset | null;
  family?: string;
  values?: Record<string, unknown>;
  plan?: Record<string, unknown>;
  start?: Record<string, unknown>;
  run?: FizgigRun;
}

export type TrainingStrategy = 'test' | 'formal';
export type TrainingJobStrategy = TrainingStrategy | 'continue';
export type TrainingQueueStatus =
  | 'queued' | 'uploading' | 'starting' | 'running' | 'waiting_approval'
  | 'completed' | 'approved' | 'failed' | 'blocked' | 'stopped'
  | 'canceled' | 'paused' | 'interrupted';

export interface TrainingSample {
  name: string;
  path: string;
  epoch?: number | null;
  time?: number;
  prompt?: string;
  url?: string;
  local?: string;
}

export interface TrainingArtifact {
  name: string;
  path: string;
  size: number;
  url: string;
  remote?: boolean;
}

export interface TrainingQueueJob {
  id: string;
  name: string;
  strategy: TrainingJobStrategy;
  status: TrainingQueueStatus;
  family: string;
  target_lora: string;
  lora_name: string;
  epochs: number;
  megapixels: string;
  formal_epochs: number;
  formal_megapixels: string;
  preset: string;
  sample_prompt: string;
  sample_prompts?: string[];
  force: boolean;
  created: number;
  started?: number | null;
  ended?: number | null;
  error?: string;
  waiting_for_runtime?: boolean;
  warnings?: string[];
  problems?: string[];
  progress?: FizgigRunProgress | null;
  run?: FizgigRun;
  samples?: TrainingSample[];
  artifacts?: TrainingArtifact[];
  samples_error?: string;
  backup?: {
    paths?: string[];
    state?: 'running' | 'done' | 'failed';
    ok?: boolean;
    repo?: string;
    prefix?: string;
    files?: number;
    bytes?: number;
    missing?: string[];
    skipped?: string[];
    deleted?: boolean;
    error?: string;
  } | null;
  resource_plan?: {
    need_gb: number | null;
    gpu: string;
    usd_per_hour?: number;
    switched_from?: string;
    precision?: string;
    megapixels?: number;
    known?: boolean;
    reason?: string;
  } | null;
  parent_test?: string | null;
  approved_job?: string | null;
  parent_job?: string | null;
  target_epochs?: number;
  continue_mode?: 'after_current' | 'now';
  fizgig_run_id?: string;
  continue_result?: Record<string, unknown>;
  values?: Record<string, unknown>;
  plan?: Record<string, unknown>;
  train_mode?: 'auto' | 't2i' | 'i2i';
  edit_instruction?: string;
  control_dataset?: string;
}

export interface TrainingQueueSummary {
  jobs: TrainingQueueJob[];
  counts: Partial<Record<TrainingQueueStatus, number>>;
  active: TrainingQueueJob | null;
}

export interface TrainingEnqueueInput {
  name: string;
  strategy?: TrainingStrategy;
  family?: string;
  lora_name?: string;
  epochs?: number;
  megapixels?: string;
  test_epochs?: number;
  test_megapixels?: string;
  preset?: string;
  sample_prompt?: string;
  sample_prompts?: string[];
  formal_epochs?: number;
  formal_megapixels?: string;
  force?: boolean;
  on_conflict?: 'fail' | 'suffix' | 'overwrite';
  overrides?: Record<string, unknown>;
  train_mode?: 'auto' | 't2i' | 'i2i';
  edit_instruction?: string;
  control_dataset?: string;
}

export interface SamplePromptsInput {
  dataset: string;
  count?: number;
  trigger?: string;
  mode?: TrainingStrategy;
  direction?: string;
  provider_id?: string;
  model_id?: string;
}

export interface SamplePromptResult {
  prompts: string[];
  dataset: string;
  trigger?: string;
  provider_id?: string;
  model_id?: string;
}

export interface TrainingApproveInput {
  epochs?: number;
  megapixels?: string;
  on_conflict?: 'fail' | 'suffix' | 'overwrite';
}

export interface TrainingContinueInput {
  target_epochs: number;
  mode?: 'after_current' | 'now';
  confirm_stop?: boolean;
  sample_reference_dataset?: string;
  sample_reference_dir?: string;
  sample_references?: string[];
  sample_pairing?: 'one_to_one' | 'matrix' | 'first_only';
  sample_use_ref_captions?: boolean;
  sample_max_outputs?: number;
  sample_prompts?: string[];
  sample_prompts_exact?: string[];
  sample_every_n_epochs?: number;
}

export type ModalRuntimePhase =
  | 'unconfigured' | 'stopped' | 'preparing' | 'deploying'
  | 'starting_fizgig' | 'ready' | 'stopping' | 'error';

export interface ModalRuntimeConfig {
  project_dir: string;
  app_file: string;
  cli_path: string;
  app_name: string;
  profile: string;
  environment: string;
  gpu: string;
  allowed_gpus?: string[];
  auto_gpu?: boolean;
  min_containers: number;
  scaledown_seconds: number;
  prefetch_models: boolean;
  auto_proxy_token: boolean;
  auto_stop: boolean;
  stop_grace_seconds: number;
  startup_timeout_seconds: number;
}

export interface ModalRuntimeInput extends Partial<ModalRuntimeConfig> {
  fizgig_url?: string;
  proxy_token?: string;
}

export interface ModalGpuOption {
  id: string;
  label: string;
  vram_gb: number;
  usable_gb: number;
  usd_per_hour: number;
}

export interface ModalRuntimeStatus extends ModalRuntimeConfig {
  app_file_resolved: string;
  cli_resolved: string;
  cli_found: boolean;
  project_exists: boolean;
  app_file_exists: boolean;
  configured: boolean;
  phase: ModalRuntimePhase;
  detail: string;
  error: string;
  owned: boolean;
  logs: string[];
  started_at?: number | null;
  ready_at?: number | null;
  stopped_at?: number | null;
  auto_stopped: boolean;
  auto_stop_wait?: number | null;
  fizgig_url: string;
  has_proxy_token: boolean;
  gpu_catalog?: ModalGpuOption[];
  gpu_price_source?: string;
  queue: {
    jobs: number;
    busy: boolean;
    pending_approval: number;
    queued: number;
  };
}

export interface ModalInstance extends ModalRuntimeConfig {
  id: string;
  name: string;
  workspace_volume?: string;
  created: number;
  updated: number;
}

export interface ModalInstanceInput extends Partial<ModalRuntimeConfig> {
  name?: string;
  workspace_volume?: string;
}

export interface ModalInstances {
  active_id: string;
  instances: ModalInstance[];
}

export interface ModalInstanceCheck {
  project_dir: string;
  app_file_resolved: string;
  cli_resolved: string;
  cli_found: boolean;
  project_exists: boolean;
  app_file_exists: boolean;
  configured: boolean;
}

export type WorkflowMode = 'existing' | 'collect';
export type WorkflowStatus =
  | 'running' | 'waiting_review' | 'waiting_spend' | 'waiting_test_approval'
  | 'waiting_release' | 'waiting_human' | 'completed' | 'failed' | 'canceled';
export type WorkflowStepKey = string;
export type WorkflowStepStatus = 'pending' | 'running' | 'waiting' | 'done' | 'skipped' | 'failed';
export type WorkflowNodeStatus =
  | 'pending' | 'ready' | 'running' | 'waiting' | 'done' | 'failed'
  | 'skipped' | 'canceled';

export interface WorkflowStep {
  key: WorkflowStepKey;
  label: string;
  status: WorkflowStepStatus;
  detail: string;
  action: string;
  started?: number | null;
  ended?: number | null;
}

export interface WorkflowNodeAgentMessage {
  ts: number;
  role: 'assistant' | 'thinking' | 'tool' | 'error';
  text?: string;
  tool?: string;
  status?: string;
  arguments?: Record<string, unknown>;
  preview?: string;
}

export interface WorkflowNode {
  id: string;
  key: string;
  role: string;
  title: string;
  kind: string;
  status: WorkflowNodeStatus;
  depends_on: string[];
  gate: string;
  gate_approved: string;
  input: Record<string, unknown>;
  output: Array<Record<string, unknown>>;
  result: Record<string, unknown>;
  error: string;
  detail?: string;
  attempts: number;
  agent: {
    status: string;
    started?: number | null;
    ended?: number | null;
    session_id?: string;
  };
  policy: Record<string, unknown>;
  agent_messages: WorkflowNodeAgentMessage[];
}

export interface WorkflowEvent {
  ts: number;
  level: string;
  message: string;
  step: string;
}

export interface WorkflowArtifact {
  name: string;
  path: string;
  size: number;
  url: string;
}

export interface Workflow {
  id: string;
  name: string;
  goal?: string;
  mode: WorkflowMode;
  status: WorkflowStatus;
  current_step: string;
  current_nodes?: string[];
  nodes?: WorkflowNode[];
  steps: WorkflowStep[];
  config: Record<string, unknown>;
  created: number;
  updated: number;
  error: string;
  job_id?: string | null;
  dataset_job_id?: string | null;
  queue: { test?: string | null; formal?: string | null };
  runtime_held?: boolean;
  started_modal?: boolean;
  artifacts: WorkflowArtifact[];
  events: WorkflowEvent[];
  links: Record<string, string>;
}

export interface WorkflowStartInput {
  name: string;
  mode?: WorkflowMode;
  sources?: Array<{ name: string; tags: string }>;
  limit?: number;
  ratings?: string;
  min_size?: number;
  caption_mode?: string;
  trigger?: string;
  scheme?: string;
  preset?: string;
  normalize?: boolean;
  upscale?: boolean;
  family?: string;
  lora_name?: string;
  sample_prompt?: string;
  sample_prompts?: string[];
  test_epochs?: number;
  test_megapixels?: string;
  formal_epochs?: number;
  formal_megapixels?: string;
  repeats?: number;
  batch_size?: number;
  tag_dropout?: number;
  no_shuffle?: boolean;
  download_artifacts?: boolean;
  confirm_spend?: boolean;
}

export interface StageStartResponse {
  job_id: string;
  warnings?: string[];
  [key: string]: unknown;
}

export type I2iInstructionStatus =
  | 'written'
  | 'would_write'
  | 'rejected'
  | 'skipped'
  | 'error';

export interface I2iInstructionPairReport {
  pair: string;
  start: string;
  end: string;
  censoring_type: string;
  status: I2iInstructionStatus;
  instruction: string;
  requested_instruction: string;
  effective_instruction: string;
  template: string;
  skip_reason: string;
  reason: string;
  rejection_reason: string;
  written: boolean;
  would_write: boolean;
  diff_pct?: number;
  [key: string]: unknown;
}

export interface I2iInstructionReport {
  job_id?: null;
  ok: boolean;
  mode: 'instruction';
  dry_run: boolean;
  analyzed: number;
  total_pairs: number;
  would_write: number;
  written: number;
  skipped: number;
  skipped_total: number;
  skipped_pairs: Array<{ pair?: string; file?: string; reason: string }>;
  skipped_degenerate: string[];
  skipped_existing: string[];
  pairs: I2iInstructionPairReport[];
  errors: Array<{ pair?: string; file?: string; reason: string }>;
  violations: Array<{ pair?: string; file?: string; reason: string }>;
  long_pairs: Array<{ pair: string; file: string; size: string; hint: string }>;
  exclude_suggested: string[];
  template_usage: Record<string, number>;
  template_warnings: string[];
  rollback_file: string;
  [key: string]: unknown;
}

export type I2iCaptionResponse = StageStartResponse | I2iInstructionReport;

export interface PackResponse {
  train_config: string;
  status: string;
  report?: {
    images?: number;
    bucket?: { crop_median?: number };
    captions?: { coverage?: number };
  };
  warnings?: string[];
}

export interface NormalizeResponse {
  preset: string;
  long_edge_cap: number;
  normalized: number;
  unchanged: number;
  cached: number;
  failed: number;
  total: number;
  note?: string;
}

export type CaptionMode = 'long' | 'casual' | 'booru' | 'sd';

export interface UiSettings {
  sources?: string[];
  sourceTags?: Record<string, string>;
  limit?: number;
  ratings?: string;
  mode?: CaptionMode;
  scheme?: string;
  trigger?: string;
  name?: string;
  topupCount?: number;
  preset?: string;
  upscale?: boolean;
  comfyuiUrl?: string;
  upscaleWorkflow?: string;
}

export interface ImportResult {
  name: string;
  imported: number;
  captioned: number;
  series?: string;
  skipped?: Record<string, number>;
  near_duplicates?: Array<{ file: string }>;
}

export interface CropSaveResult {
  ok: boolean;
  file: string;
  size: [number, number];
  from_size: [number, number];
  orig_size: [number, number];
  bucket: { width: number; height: number } | null;
}

export interface RawListing {
  name: string;
  preset: string;
  rejected: string[];
  rejected_count: number;
  items: Array<{
    file: string;
    url: string;
    media: 'image' | 'video';
    source: string;
    width: number;
    height: number;
    cropped: boolean;
    src_size: [number, number] | null;
    cropV: number;
  }>;
}

export interface RawImportResult {
  ok: boolean;
  name: string;
  imported: number;
  files: string[];
  skipped: Record<string, number>;
}

export interface BulkDeleteDatasetsResult {
  ok: boolean;
  deleted: string[];
  failed: Array<{ name: string; error: string }>;
}

export interface MergeDatasetsResult {
  ok: boolean;
  name: string;
  images: number;
  captioned: number;
  sources: string[];
  series?: string;
  deleted_sources?: string[];
}

export interface SourceDefinition {
  id: string;
  label: string;
  defaultTags: string;
}

export interface AgentContext {
  route: string;
  project?: string;
  stage?: string;
  preview?: boolean;
}

export interface AgentStatus {
  available: boolean;
  error: string | null;
  running: number;
  runtime: 'pi-agent';
  runtime_path: string;
  runtime_version: string;
  node_version: string;
  agent_dir: string;
  global_config_used?: false;
  model: AgentRuntimeModel | null;
  model_name: string;
  model_source?: 'studio' | 'pi-default';
  pi_default_model?: AgentRuntimeModel | null;
  shell_available: boolean;
  warnings: string[];
}

export interface AgentModelInfo {
  provider_id: string;
  model_id: string;
  model_name: string;
  reasoning?: boolean;
  input?: string[];
  context_window?: number;
  max_tokens?: number;
}

export interface AgentModelCatalog {
  ok: boolean;
  error: string;
  agent_dir: string;
  selected: AgentRuntimeModel | null;
  selection_valid: boolean | null;
  effective: AgentRuntimeModel | null;
  pi_default: AgentRuntimeModel | null;
  models: AgentModelInfo[];
  warnings: string[];
}

export interface AgentAuthProvider {
  provider_id: string;
  auth_type: 'api_key' | 'oauth' | '';
  configured: boolean;
  custom?: boolean;
  base_url?: string;
  keyless?: boolean;
}

export interface AgentAuthInput {
  provider_id: string;
  method: 'api_key' | 'oauth' | 'custom';
  api_key?: string;
  base_url?: string;
}

export interface AgentAuthConfig {
  ok: boolean;
  agent_dir: string;
  auth_path: string;
  global_config_used: false;
  default_provider: string;
  default_model: string;
  providers: AgentAuthProvider[];
  warnings?: string[];
  methods: Array<{ id: 'api_key' | 'oauth'; label: string }>;
  custom_provider?: {
    provider_id: string;
    base_url: string;
    keyless: boolean;
    models: string[];
  };
}

export interface AgentMcpTool {
  name: string;
  description: string;
  group: 'ldp' | 'studio' | 'other' | string;
}

export interface AgentMcpCatalog {
  ok: boolean;
  server: string;
  studio_available: boolean;
  count: number;
  tools: AgentMcpTool[];
  warnings: string[];
}

export interface AgentRuntimeModel {
  provider_id: string;
  model_id: string;
  model_name?: string;
  selection_source?: string;
}

export interface ModelSelection {
  provider_id: string;
  model_id: string;
}

export interface ModelProvider {
  id: string;
  name: string;
  base_url: string;
  wire_api: 'chat-completions' | 'responses';
  source: 'studio';
  editable: boolean;
  has_token: boolean;
  auth_kind: 'studio';
  manual_models: string[];
  allow_unverified: boolean;
  compatible: boolean;
}

export interface ModelInfo {
  id: string;
  display_name: string;
  provider_id: string;
  source: 'discovered' | 'manual';
  available: boolean;
  verification: 'valid' | 'unverified';
  owned_by?: string;
  description?: string;
  input_modalities?: string[];
  supports_images?: boolean | null;
  recommended_api?: string;
  api_endpoints?: Record<string, string>;
  supports_reasoning?: boolean;
  reasoning_efforts?: string[];
}

export interface ModelValidation {
  status: 'valid' | 'invalid' | 'unknown';
  detail: string;
  checked_at: number;
  suggestions: string[];
}

export interface ModelProviderSettings {
  providers: ModelProvider[];
  provider: ModelProvider | null;
  models: ModelInfo[];
  models_status: 'ok' | 'error' | 'stale';
  models_detail: string;
  models_cached: boolean;
  selection: ModelSelection;
  validation: ModelValidation;
  config_path: string;
}

export interface ModelProviderInput {
  name?: string;
  base_url?: string;
  wire_api?: 'chat-completions' | 'responses';
  api_key?: string | null;
  manual_models?: string[];
  allow_unverified?: boolean;
}

export interface AgentMessageBase {
  id: string;
  ts: number;
}

export interface AgentUserMessage extends AgentMessageBase {
  role: 'user';
  text: string;
}

export interface AgentAssistantMessage extends AgentMessageBase {
  role: 'assistant';
  text: string;
}

export interface AgentThinkingMessage extends AgentMessageBase {
  role: 'thinking';
  text: string;
  status: 'in_progress' | 'completed' | 'failed';
}

export interface AgentErrorMessage extends AgentMessageBase {
  role: 'error';
  text: string;
  code?: string;
  provider_id?: string;
  model_id?: string;
  suggestions?: string[];
  settings_route?: string;
}

export interface AgentToolMessage extends AgentMessageBase {
  role: 'tool';
  item_id: string;
  message_key?: string;
  server: string;
  tool: string;
  arguments: Record<string, unknown>;
  status: string;
  result_preview?: string;
  error?: string;
}

export interface AgentCommandMessage extends AgentMessageBase {
  role: 'command';
  item_id: string;
  message_key?: string;
  command: string;
  status: string;
  exit_code?: number;
}

export interface AgentNoticeMessage extends AgentMessageBase {
  role: 'notice';
  text: string;
}

export type AgentMessage =
  | AgentUserMessage
  | AgentAssistantMessage
  | AgentThinkingMessage
  | AgentErrorMessage
  | AgentToolMessage
  | AgentCommandMessage
  | AgentNoticeMessage;

export interface AgentSession {
  id: string;
  title: string;
  created: number;
  updated: number;
  status: 'idle' | 'running' | 'error';
  context: AgentContext | null;
  runtime_model?: AgentRuntimeModel | null;
  mcp?: { connected: boolean; tools: number; error?: string };
  context_available: boolean;
  messages: AgentMessage[];
}

export interface AgentSessionSummary {
  id: string;
  title: string;
  created: number;
  updated: number;
  status: 'idle' | 'running' | 'error';
  message_count: number;
  preview: string;
  context_available: boolean;
}

export interface AgentStreamEvent {
  type: 'session' | 'error';
  session?: AgentSession;
  message?: string;
}
