export type JobStatus = 'queued' | 'running' | 'review' | 'done' | 'error' | 'canceled';
export type JobKind = 'pipeline' | 'topup' | 'recover' | 'caption' | 'upscale';
export type JobStage = 'fetch' | 'caption' | 'upscale' | 'build';
export type ProjectStage = 'curate' | 'caption' | 'upscale' | 'package';
export type WorkspaceStage = 'library' | 'collect' | ProjectStage;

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
