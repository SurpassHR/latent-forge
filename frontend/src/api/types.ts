export type JobStatus = 'queued' | 'running' | 'review' | 'done' | 'error' | 'canceled';
export type JobKind = 'pipeline' | 'topup' | 'recover' | 'caption' | 'upscale';
export type JobStage = 'fetch' | 'caption' | 'upscale' | 'build';
export type ProjectStage = 'curate' | 'caption' | 'upscale' | 'package' | 'train';
export type WorkspaceStage = 'library' | 'collect' | 'queue' | ProjectStage;

export interface DatasetSummary {
  name: string;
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
}

export interface DatasetDetail {
  name: string;
  items: DatasetItem[];
  trigger: string;
  built?: boolean;
  has_raw: boolean;
  recoverable?: boolean;
  preset?: string;
  cfg?: Partial<JobConfig> | null;
  live?: boolean;
  stage?: JobStage;
  progress?: number;
  mtime?: number;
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

export interface ComfyStatus {
  reachable: boolean;
  detail: string;
}

export interface UpscaleStatus {
  name: string;
  preset: string;
  summary?: Record<string, unknown>;
  hr_files: number;
  total: number;
  needed: number;
  pending: number;
  files: string[];
  failures: Array<{ file: string; error: string }>;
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
}

export interface FizgigTrainInput {
  name: string;
  family?: string;
  lora_name?: string;
  epochs?: number;
  megapixels?: string;
  preset?: string;
  sample_prompt?: string;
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
}

export interface TrainingQueueJob {
  id: string;
  name: string;
  strategy: TrainingStrategy;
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
  force: boolean;
  created: number;
  started?: number | null;
  ended?: number | null;
  error?: string;
  warnings?: string[];
  problems?: string[];
  progress?: FizgigRunProgress | null;
  run?: FizgigRun;
  samples?: TrainingSample[];
  parent_test?: string | null;
  approved_job?: string | null;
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
  formal_epochs?: number;
  formal_megapixels?: string;
  force?: boolean;
  overrides?: Record<string, unknown>;
}

export interface TrainingApproveInput {
  epochs?: number;
  megapixels?: string;
}

export interface StageStartResponse {
  job_id: string;
  [key: string]: unknown;
}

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
  codex_path: string | null;
  error: string | null;
  running: number;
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

export interface AgentErrorMessage extends AgentMessageBase {
  role: 'error';
  text: string;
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

export type AgentMessage =
  | AgentUserMessage
  | AgentAssistantMessage
  | AgentErrorMessage
  | AgentToolMessage
  | AgentCommandMessage;

export interface AgentSession {
  id: string;
  title: string;
  created: number;
  updated: number;
  status: 'idle' | 'running' | 'error';
  thread_id: string | null;
  context: AgentContext | null;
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
}

export interface AgentStreamEvent {
  type: 'session' | 'error';
  session?: AgentSession;
  message?: string;
}
