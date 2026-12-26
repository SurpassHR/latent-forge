export type MediaKind = 'image' | 'video';
export type OriginType = 'generated' | 'uploaded';
export type ViewMode = 'grid' | 'batch';
export type GridSize = 'small' | 'medium' | 'large';
export type ActiveRoute =
  | 'home'
  | 'library'
  | 'collection'
  | 'pairing'
  | 'prompt-templates'
  | 'templates'
  | 'training'
  | 'servers'
  | 'import'
  | 'privacy'
  | 'mask'
  | 'trash'
  | 'edit';
export type SidebarNavItemId =
  | 'library'
  | 'pairing'
  | 'trash'
  | 'privacy'
  | 'mask'
  | 'training'
  | 'servers';
export type EditorSubMode = 'view' | 'edit' | 'crop';
export type CropPreset = '16:9' | '9:16' | '1:1' | '2:3' | '3:4' | 'free';
export type CollectionSortField = 'updated' | 'created' | 'name' | 'type' | 'count';
export type SortDirection = 'asc' | 'desc';

export interface CollectionSortConfig {
  field: CollectionSortField;
  direction: SortDirection;
}

export type ImageModelId = 'flux-dev' | 'sdxl-base';
export type VideoModelId = 'wan-2.1';
export type ThinkingLevel = 'low' | 'medium' | 'high';

export type DatasetType = 'normal' | 't2i' | 'i2i' | 'i2i_val' | 'annotation';

export interface DatasetTypeMeta {
  type: DatasetType;
  label: string;
  shortLabel: string;
  /** Icon-only abbreviation used on 150px (小) grid cards. */
  microLabel: string;
  isValidation: boolean;
  isTrainable: boolean;
  baseMode: 'normal' | 't2i' | 'i2i';
  description: string;
}

export const DATASET_TYPE_OPTIONS: DatasetTypeMeta[] = [
  {
    type: 'normal',
    label: '普通集合',
    shortLabel: '普通',
    microLabel: '普',
    isValidation: false,
    isTrainable: false,
    baseMode: 'normal',
    description: '通用素材整理集合，不属于 T2I 或 I2I 训练/验证数据集',
  },
  {
    type: 't2i',
    label: 'T2I 训练集',
    shortLabel: 'T2I 训练',
    microLabel: 'T2I',
    isValidation: false,
    isTrainable: true,
    baseMode: 't2i',
    description: '用于文生图 LoRA 训练的图片与打标文本集合',
  },
  {
    type: 'i2i',
    label: 'I2I 训练集',
    shortLabel: 'I2I 训练',
    microLabel: 'I2I',
    isValidation: false,
    isTrainable: true,
    baseMode: 'i2i',
    description: '包含 Start 原图 / End 目标图配对及编辑指令的图生图训练集',
  },
  {
    type: 'i2i_val',
    label: 'I2I 验证集',
    shortLabel: 'I2I 验证',
    microLabel: 'I2I·V',
    isValidation: true,
    isTrainable: false,
    baseMode: 'i2i',
    description: '可为集合内每张参考图单独配置编辑提示词，推送 I2I 训练时作为采样验证集',
  },
  {
    type: 'annotation',
    label: '标注数据集',
    shortLabel: '标注',
    microLabel: '标',
    isValidation: false,
    isTrainable: false,
    baseMode: 'normal',
    description: '保存隐私检测与人工确认结果（bbox/seg 归一化坐标），不参与 T2I/I2I 训练，也不能作为合并来源',
  },
];

export type DatasetConfigChoice = DatasetType | 'i2i_linked';

export interface DatasetConfigChoiceMeta {
  type: DatasetConfigChoice;
  label: string;
  description: string;
  /** Persisted collection.datasetType (linked I2I is stored as an i2i collection with i2i sources). */
  datasetType: DatasetType;
}

export const DATASET_CONFIG_TYPE_OPTIONS: DatasetConfigChoiceMeta[] =
  DATASET_TYPE_OPTIONS.flatMap((opt) => {
    const base: DatasetConfigChoiceMeta = {
      type: opt.type,
      label: opt.label,
      description: opt.description,
      datasetType: opt.type,
    };
    if (opt.type !== 'i2i') return [base];
    return [
      base,
      {
        type: 'i2i_linked' as const,
        label: 'I2I 关联数据集',
        description:
          '动态关联多个未合并的普通 I2I 训练集，实时合并配对与编辑指令，不复制源素材',
        datasetType: 'i2i',
      },
    ];
  });

export function getDatasetTypeMeta(type?: string | null): DatasetTypeMeta {
  return DATASET_TYPE_OPTIONS.find((o) => o.type === type) || DATASET_TYPE_OPTIONS[0];
}

export function getDatasetConfigChoiceMeta(
  choice?: string | null
): DatasetConfigChoiceMeta {
  return (
    DATASET_CONFIG_TYPE_OPTIONS.find((o) => o.type === choice) ||
    DATASET_CONFIG_TYPE_OPTIONS[0]
  );
}

export interface AnnotationBBoxGeometry {
  kind: 'bbox';
  x: number;
  y: number;
  w: number;
  h: number;
}

export interface AnnotationSegGeometry {
  kind: 'seg';
  points: [number, number][];
}

export type AnnotationGeometry = AnnotationBBoxGeometry | AnnotationSegGeometry;

export interface AnnotationRecord {
  id: string;
  collectionId: string;
  assetId: string;
  sourceAssetId?: string;
  sourceCollectionId?: string;
  imageSha256?: string;
  coordinateSpaceId?: string;
  label: string;
  geometry: AnnotationGeometry;
  confidence: number | null;
  model: string;
  sourceRun: string;
  reviewed: boolean;
  createdAt: number;
  updatedAt: number;
}

export interface AnnotationCreateInput {
  assetId: string;
  label: string;
  geometry: AnnotationGeometry;
  confidence?: number | null;
  model?: string;
  sourceRun?: string;
  reviewed?: boolean;
}

export interface AnnotationPatchInput {
  label?: string;
  geometry?: AnnotationGeometry;
  confidence?: number | null;
  model?: string;
  sourceRun?: string;
  reviewed?: boolean;
}

export interface AnnotationDatasetSummary {
  id: string;
  collectionId: string;
  name: string;
  parentId: string | null;
  datasetType: 'annotation';
  sourceCollectionId: string;
  model: string;
  sourceRun: string;
  createdAt: number;
  updatedAt: number;
  trashed: boolean;
  assetCount: number;
  availableAssetCount?: number;
  unavailableAssetCount?: number;
  annotationCount: number;
  reviewedCount: number;
  storageMode?: string;
  legacy?: boolean;
  writable?: boolean;
  linked?: boolean;
}

export interface AnnotationDatasetDetail extends AnnotationDatasetSummary {
  coordinateSpace?: Record<string, unknown>;
  assets: AnnotationDatasetAsset[];
  annotations: AnnotationRecord[];
}

export interface AnnotationDatasetAsset extends MediaAsset {
  assetId: string;
  sourceAssetId: string;
  sourceCollectionId: string;
  sourceSha256?: string;
  width: number | null;
  height: number | null;
  annotations: AnnotationRecord[];
  annotationCount: number;
  reviewedCount: number;
}

export type PrivacyDetectionJobStatus =
  | 'queued'
  | 'running'
  | 'canceling'
  | 'completed'
  | 'partial'
  | 'failed'
  | 'canceled'
  | 'interrupted';

export interface PrivacyDetectionSource {
  kind: 'asset' | 'collection' | 'file';
  id?: string;
  collectionId?: string;
  assetId?: string;
  title?: string;
  path?: string;
}

export interface PrivacyDetectionBBox {
  x: number;
  y: number;
  width: number;
  height: number;
}

export interface PrivacyDetectionGeometry {
  kind: 'seg' | 'bbox';
  points?: [number, number][];
  x?: number;
  y?: number;
  width?: number;
  height?: number;
}

export interface PrivacyDetectionItem {
  label: string;
  confidence: number;
  kind: 'seg' | 'bbox';
  geometry: PrivacyDetectionGeometry;
  bbox: PrivacyDetectionBBox;
  model: string;
}

export interface PrivacyDetectionResult {
  index: number;
  source: PrivacyDetectionSource;
  status: 'ok' | 'empty' | 'error';
  detections: PrivacyDetectionItem[];
  error: string | null;
  width: number | null;
  height: number | null;
  durationMs: number;
  engine: 'seg' | 'bbox' | null;
  fallbackReason: string;
}

export interface PrivacyDetectionJobModel {
  seg?: {
    available?: boolean;
    supported?: boolean;
    version?: string | null;
    source?: string;
    reason?: string;
  } | null;
  bbox?: Array<{
    name: string;
    label?: string;
    path?: string;
    version?: string;
    loaded?: boolean;
  }>;
  device?: string | null;
  fallbackAvailable?: boolean;
  warnings?: string[];
}

export interface PrivacyDetectionJob {
  schema?: number;
  id: string;
  status: PrivacyDetectionJobStatus;
  stage: string;
  total: number;
  processed: number;
  completed: number;
  failed: number;
  progress: number;
  percent: number;
  confidence?: number;
  device?: string;
  current?: {
    index: number;
    total: number;
    source: PrivacyDetectionSource;
  } | null;
  items?: Array<{
    source: PrivacyDetectionSource;
    path: string | null;
    preflightError?: string;
  }>;
  results: PrivacyDetectionResult[];
  model?: PrivacyDetectionJobModel;
  error?: string;
  createdAt: number;
  startedAt?: number | null;
  updatedAt: number;
  finishedAt?: number | null;
}

export interface PrivacyDetectionJobSummary
  extends Omit<PrivacyDetectionJob, 'results' | 'items'> {
  resultCount: number;
  lastResult?: PrivacyDetectionResult | null;
}

export type PrivacyDetectionModelKind = 'seg' | 'bbox';

export interface PrivacyDetectionManagedModel {
  id: string;
  name: string;
  label: string;
  kind: PrivacyDetectionModelKind;
  filename: string;
  relativePath: string;
  path: string | null;
  sourceUrl: string;
  sha256: string;
  actualSha256: string;
  size: number | null;
  actualSize: number | null;
  downloadedAt: string | null;
  verified: boolean;
  available: boolean;
  exists: boolean;
  active: boolean;
  effective: boolean;
  builtin: boolean;
  registered: boolean;
  error: string;
  version: string | null;
}

export interface PrivacyDetectionModelDownloadResult {
  ok: boolean;
  downloaded?: boolean;
  model?: PrivacyDetectionManagedModel;
  models?: PrivacyDetectionManagedModel[];
  cacheDir?: string;
  message?: string;
}

export interface PrivacyDetectionModelDeleteResult {
  ok: boolean;
  deleted: boolean;
  id: string;
  message?: string;
  file?: string;
  kind?: PrivacyDetectionModelKind;
  name?: string;
  cacheDir?: string;
}

export interface PrivacyDetectionModelStatus {
  models?: PrivacyDetectionManagedModel[];
  seg: {
    configured: boolean;
    source: string;
    path: string | null;
    available: boolean;
    version: string | null;
    id?: string | null;
    name?: string | null;
    activeModelId?: string | null;
    effectiveModelId?: string | null;
  };
  bbox: Array<{
    id?: string;
    name: string;
    label: string;
    kind?: 'bbox';
    path: string;
    url: string;
    repoId: string;
    revision: string;
    repoPath: string;
    sha256: string;
    size: number;
    available: boolean;
    error: string;
    version: string | null;
    active?: boolean;
    builtin?: boolean;
  }>;
  active?: {
    seg: string | null;
    bbox: string[];
  };
  cacheDir: string;
  segDir: string;
  bboxDir: string;
  registryPath?: string;
  device: string;
  autoDownload: boolean;
  dependencies: {
    ultralytics: boolean;
    torch: boolean;
  };
}

export interface PrivacyDetectionSaveResult {
  dataset: AnnotationDatasetDetail;
  target: {
    collectionId: string;
    name: string;
  };
  addedAssets: number;
  addedAnnotations: number;
  totalAssets: number;
  totalAnnotations: number;
}

export type DatasetScheme = 'anime_character' | 'real_person' | 'style' | 'scenery';
export type CaptionMode = 'long' | 'short' | 'tags';

export interface AssetI2iInstruction {
  collectionId: string;
  collectionName: string;
  instruction: string;
}

export interface CropBox {
  x: number; // 0..100 percentage
  y: number;
  w: number;
  h: number;
}

export interface MediaAsset {
  id: string;
  title: string;
  kind: MediaKind;
  origin: OriginType;
  aspectRatio: string; // e.g. '2:3', '16:9', '1:1', '9:16'
  numericRatio: number; // width / height
  dimensions?: string; // e.g. '3565x5653'
  durationSec?: number;
  resolution?: string; // '1K' | '2K' | '720p' | '360p'
  model?: string;
  thinkingLevel?: ThinkingLevel;
  prompt?: string;
  ingredientIds?: string[];
  thumbnailUrl: string;
  originalThumbnailUrl?: string;
  sha256?: string | null;
  previewTint?: string;
  favorite: boolean;
  collectionId: string | null; // null = root library
  dateGroup: string; // e.g. '今天'
  createdAt: number;
  trashed: boolean;
  trashedAt?: number;
  generating?: boolean;
  progress?: number;

  // Latent Forge capabilities
  upscaled?: boolean;
  upscaling?: boolean;
  upscaleProgress?: number;
  upscaleStage?: string;
  upscaleScale?: '2x' | '4x';
  cropBox?: CropBox;
  cropSkipped?: boolean;
  caption?: string;
  captionStatus?: 'none' | 'running' | 'done';
  captionModel?: string;
  /** 描述性打标：客观描述素材画面内容。 */
  description?: string;

  // Annotation dataset linked-source fields (never a copied image)
  linked?: boolean;
  availability?: 'available' | 'trashed' | 'missing' | 'deleted' | string;
  unavailable?: boolean;
  unavailableReason?: string;
  sourceAssetId?: string;
  sourceCollectionId?: string;
  sourceSha256?: string;
  width?: number | null;
  height?: number | null;
  annotations?: AnnotationRecord[];
  annotationCount?: number;
  reviewedCount?: number;
  source?: {
    assetId: string;
    collectionId: string;
    sha256: string;
    imagePath?: string | null;
    width?: number | null;
    height?: number | null;
    availability: string;
  };
  annotationCollectionId?: string;
  /** Editable Mask Desk effects saved with the asset. */
  maskData?: unknown[];
  maskBaseUrl?: string | null;
}

export interface CollectionItem {
  id: string;
  name: string;
  parentId: string | null; // null = root collection
  favorite: boolean;
  dateGroup: string;
  createdAt: number;
  updatedAt?: number;
  trashed: boolean;
  expanded?: boolean;

  // Dataset config fields
  datasetType?: DatasetType;
  triggerWord?: string;
  scheme?: DatasetScheme;
  captionMode?: CaptionMode;
  sourceCollectionIds?: string[];
}

/**
 * A workspace is the top-level data domain: its own collections, assets and
 * training queue, each in an isolated database. All workspaces are peers —
 * there is no primary/secondary distinction.
 */
export interface WorkspaceItem {
  id: string;
  name: string;
  coverAssetId?: string | null;
  pinned?: boolean;
}

export interface MaskDeskSeed {
  nonce: number;
  collectionId?: string | null;
  assetIds?: string[];
}

/** Per-workspace storage summary used by the home page card grid. */
export interface WorkspaceSummary {
  id: string;
  name: string;
  pinned: boolean;
  assetCount: number;
  collectionCount: number;
  updatedAt: number;
  /** Representative asset of that workspace, resolved inside its own DB. */
  coverAssetId?: string | null;
}

export interface AppSettings {
  viewMode: ViewMode;
  gridSize: GridSize;
  showTileDetails: boolean;
  showPromptComposer: boolean;
  clearPromptOnSubmit: boolean;
  collectionSort?: CollectionSortConfig;
  canvasCollectionSort?: CollectionSortConfig;
}

export interface PromptSettings {
  mode: 'image' | 'video';
  videoSubMode: 'frames' | 'ingredients';
  aspectRatio: string;
  imageModel: ImageModelId;
  videoModel: VideoModelId;
  imageResolution: '1K' | '2K';
  videoResolution: '360p' | '720p';
  thinkingLevel: ThinkingLevel;
  count: 1 | 2 | 3 | 4;
  durationStep: number; // 0..12
}

export interface AgentConfig {
  enabled: boolean;
  sidebarOpen: boolean;
  sidebarWidth: number;
  confirmBeforeGenerate: 'always' | 'never';
  defaultMode: 'image' | 'video';
  memories: string[];
}

export type ServerKind = 'fizgig' | 'modal' | 'colab' | 'comfyui' | 'caption';

export interface ModalGpuOption {
  id: string;
  label: string;
  vram_gb: number;
  usable_gb: number;
  usd_per_hour: number;
}

export interface ColabAcceleratorOption {
  id: string;
  label: string;
  kind: 'gpu' | 'tpu' | 'cpu';
  vram_gb: number | null;
  cli_flag: string;
  cli_value: string;
  tier_hint: string;
  cu_per_hour?: number | null;
  cu_per_hour_high_mem?: number | null;
  cu_rate_note?: string;
}

export interface ColabUsageInfo {
  balance?: number | null;
  rateHourly?: number | null;
  activeAssignments?: number | null;
  raw?: string;
}

export interface ColabServerConfig {
  cli_path: string;
  session_name: string;
  accelerator: string;
  high_mem: boolean;
  auth_mode: 'oauth2' | 'adc';
  auto_stop: boolean;
  idle_timeout_minutes: number;
  startup_timeout_seconds: number;
  fizgig_enabled?: boolean;
  local_port?: number;
  remote_port?: number;
  drive_mount?: boolean;
  drive_cache_dir?: string;
  model_families?: string;
  prefetch_models?: boolean;
  ssh_identity?: string;
  auto_stop_after_train?: boolean;
  modal_project_dir?: string;
}

export interface ColabResourceStats {
  device?: string;
  gpu_name?: string;
  gpu_count?: number;
  vram_used_mb?: number | null;
  vram_total_mb?: number | null;
  ram_used_mb?: number | null;
  ram_total_mb?: number | null;
  disk_used_gb?: number | null;
  disk_total_gb?: number | null;
  disk_free_gb?: number | null;
  cuda_version?: string;
  hostname?: string;
  python_version?: string;
  accelerator_kind?: 'gpu' | 'tpu' | 'cpu' | string;
}

export interface FizgigLauncherConfig {
  host: string;
  workdir: string;
  start_command: string;
  stop_command: string;
  health_url: string;
  startup_timeout_seconds: number;
  stop_timeout_seconds: number;
}

export interface ColabFizgigConfig {
  colab_server_id: string;
  local_port: number;
  remote_port: number;
  drive_mount: boolean;
  drive_cache_dir: string;
  model_families: string;
  prefetch_models: boolean;
  ssh_identity: string;
  auto_stop_after_train: boolean;
  modal_project_dir: string;
}

export interface FizgigServerConfig {
  launcher_mode?: 'ssh' | 'colab';
  launcher: FizgigLauncherConfig;
  colab_fizgig?: ColabFizgigConfig;
}

export interface ModalServerConfig {
  project_dir: string;
  app_file: string;
  cli_path: string;
  app_name: string;
  workspace_volume?: string;
  profile: string;
  environment: string;
  gpu: string;
  auto_gpu: boolean;
  allowed_gpus: string[];
  min_containers: number;
  scaledown_seconds?: number;
  prefetch_models: boolean;
  auto_proxy_token: boolean;
  auto_stop: boolean;
  stop_grace_seconds: number;
  startup_timeout_seconds: number;
}

export interface ModalRuntimeState {
  configured: boolean;
  configError: string;
  phase: string;
  detail: string;
  error: string;
  device: string;
  deviceMatches: boolean;
  logs: string[];
  autoStopWait?: number | null;
  lastSyncAt?: number | null;
  lastProbeAt?: number | null;
  cliResolved?: string;
  appFileResolved?: string;
  appState?: string;
  activeContainers?: number | null;
  skippedHttpProbe?: boolean;
  cliVersion?: string;
  authenticated?: boolean | null;
  authHint?: string;
  sessionName?: string;
  sessionUrl?: string;
  resources?: ColabResourceStats;
  usage?: string;
  usageInfo?: ColabUsageInfo | null;
  activeSessions?: string[];
  fizgigEnabled?: boolean;
  fizgigReady?: boolean;
  fizgigUrl?: string;
  tunnelActive?: boolean;
  driveMounted?: boolean;
  driveAuthWaiting?: boolean;
  driveCacheDir?: string;
  colabServerId?: string;
  colabServerName?: string;
  keepalive?: boolean;
  keepaliveReason?: string;
  autoReleaseBlocked?: boolean;
}

export interface ComfyServerConfig {
  max_short_edge: number;
  max_resolution?: number;
  workflow: string;
  color_correction: string;
  offload_device?: string;
  cache_model?: boolean;
  encode_tiled?: boolean;
  decode_tiled?: boolean;
}

export interface CaptionServerConfig {
  backend: 'local' | 'openai';
  local: {
    models_dir: string;
    model_file: string;
    mmproj_file: string;
    port: number;
    llama_server: string;
  };
  openai: {
    base_url: string;
    model: string;
    max_tokens: number;
    timeout: number;
    temperature: number;
    top_p: number;
  };
}

export type ServerConfig =
  | FizgigServerConfig
  | ModalServerConfig
  | ColabServerConfig
  | ComfyServerConfig
  | CaptionServerConfig
  | Record<string, unknown>;

export interface ServerInstance {
  id: string;
  kind: ServerKind;
  name: string;
  url: string;
  status: 'online' | 'offline' | 'starting' | 'stopping';
  active: boolean;
  latencyMs?: number;
  gpu?: string;
  autoStopIdle?: boolean;
  tokenSet?: boolean;
  passwordSet?: boolean;
  modelName?: string;
  config?: ServerConfig;
  runtime?: ModalRuntimeState;
}

export interface TrainingSample {
  id: string;
  epoch: number;
  prompt: string;
  thumbnailUrl: string;
  idx?: number;
  refUrl?: string;
  refTitle?: string;
}

export type TrainingPhase =
  | 'queued'
  | 'modal_starting'
  | 'uploading'
  | 'training'
  | 'completed'
  | 'stopped'
  | 'blocked'
  | 'failed';

export type SamplePairingMode = 'one_to_one' | 'matrix' | 'first_only';

export interface TrainingFamilyPreset {
  name: string;
  values: Record<string, string | number | boolean>;
}

export interface TrainingAdvancedField {
  key: string;
  label: string;
  kind: string;
  choices: string[];
  default: string | number | boolean | null;
  group: 'optimizer' | 'lora' | 'memory' | 'save' | 'sample' | string;
}

export interface TrainingFamilyOption {
  key: string;
  displayName: string;
  supportsEdit: boolean;
  defaultMode: 't2i' | 'i2i';
  megapixelChoices?: string[];
  defaultSampleAtFirst?: boolean;
  presets?: TrainingFamilyPreset[];
  advancedFields?: TrainingAdvancedField[];
}

export interface TrainingSampleRefItem {
  id: string;
  title: string;
  dimensions?: string;
  thumbnailUrl: string;
}

export interface TrainingSamplePreviewPair {
  refId: string;
  refTitle: string;
  prompt: string;
}

export interface TrainingSampleConfig {
  valCollectionId?: string | null;
  valCollectionName?: string;
  valCollectionType?: DatasetType | string;
  megapixels?: string;
  sampleAtFirst?: boolean;
  refCollectionId?: string;
  refAssetIds?: string[];
  refs?: TrainingSampleRefItem[];
  pairing?: SamplePairingMode;
  maxOutputs?: number;
  everyNEpochs?: number;
  previewPairs?: TrainingSamplePreviewPair[];
  outputsPerEpoch?: number;
  warnings?: string[];
  preset?: string;
  overrides?: Record<string, string | number | boolean>;
  shutdownAfterTrain?: boolean;
}

export interface TrainingEnqueueInput {
  datasetId: string;
  trainMode: 'auto' | 't2i' | 'i2i';
  family?: string;
  loraName?: string;
  targetLora?: string;
  serverId: string;
  rank: number;
  epochs: number;
  megapixels?: string;
  sampleAtFirst?: boolean;
  valCollectionId?: string | null;
  samplePrompts: string[];
  sampleRefCollectionId?: string | null;
  sampleRefAssetIds?: string[];
  samplePairing?: SamplePairingMode;
  sampleMaxOutputs?: number;
  sampleEveryNEpochs?: number;
  preset?: string;
  overrides?: Record<string, string | number | boolean>;
  shutdownAfterTrain?: boolean;
}

export interface TrainingTemplate {
  id: string;
  name: string;
  description: string;
  family: string;
  trainMode: 'auto' | 't2i' | 'i2i';
  rank: number;
  epochs: number;
  megapixels: string;
  serverId: string;
  loraBase: string;
  loraVersion: string;
  preset: string;
  overrides: Record<string, string | number | boolean>;
  sampleAtFirst: boolean;
  shutdownAfterTrain: boolean;
  sampleMaxOutputs: number;
  sampleEveryNEpochs: number;
  createdAt: number;
  updatedAt: number;
}

export type TrainingTemplateInput = Omit<
  TrainingTemplate,
  'id' | 'createdAt' | 'updatedAt'
>;

export interface PromptTemplate {
  id: string;
  name: string;
  description: string;
  prompt: string;
  model: string;
  hasExampleImage: boolean;
  exampleImageUrl: string;
  createdAt: number;
  updatedAt: number;
}

export interface PromptTemplateInput {
  name: string;
  description: string;
  prompt: string;
  model: string;
}

export interface HfBackupFile {
  kind: 'lora' | 'sample' | 'state' | 'dataset' | string;
  name: string;
  repoPath: string;
  size: number;
  skipped?: boolean;
  downloadUrl: string;
}

export interface HfBackupState {
  ok?: boolean;
  state: 'idle' | 'running' | 'done' | 'partial' | 'error';
  executor?: 'modal-cpu' | 'fizgig-host' | string;
  repo?: string;
  prefix?: string;
  repoUrl?: string;
  finalDownloadUrl?: string;
  done?: number;
  total?: number;
  currentFile?: string;
  bytes?: number;
  files?: HfBackupFile[];
  missing?: string[];
  skipped?: string[];
  deletedLocal?: boolean;
  error?: string;
  updatedAt?: number;
}

export interface HfBackupConfig {
  enabled: boolean;
  repo: string;
  path: string;
  private: boolean;
  modal_secret_name?: string;
  include: { loras: boolean; samples: boolean; states: boolean; dataset: boolean };
  delete_after_upload: boolean;
  tokenSet?: boolean;
  tokenSource?: 'studio' | 'env' | 'local' | '';
  localTokenDetected: boolean;
  tokenSync?: {
    serverId: string;
    serverName?: string;
    host: string;
    mode?: string;
    size?: number;
    syncedAt: number;
    ok: boolean;
    error?: string;
  } | null;
}

export interface HfBackupConfigPatch {
  enabled?: boolean;
  repo?: string;
  path?: string;
  private?: boolean;
  modal_secret_name?: string;
  include?: { loras: boolean; samples: boolean; states: boolean; dataset: boolean };
  delete_after_upload?: boolean;
  token?: string;
  clearToken?: boolean;
}

export interface TrainingJob {
  id: string;
  datasetId: string;
  datasetName: string;
  datasetSnapshotName?: string;
  triggerWord: string;
  trainMode: 'auto' | 't2i' | 'i2i';
  family?: string;
  loraName?: string;
  targetLora?: string;
  serverId?: string;
  serverName: string;
  gpu: string;
  rank: number;
  epochs: number;
  currentEpoch: number;
  step: number;
  totalSteps: number;
  loss: number;
  lr: string;
  speedItPerSec: number;
  etaSec: number;
  megapixels?: string;
  sampleAtFirst?: boolean;
  phase: TrainingPhase;
  samplePrompts: string[];
  sampleConfig?: TrainingSampleConfig;
  samples: TrainingSample[];
  loraFilename?: string;
  error?: string;
  fizgigRunId?: string;
  hfBackup?: HfBackupState | null;
  /** Workspace this job belongs to; the queue is global, so it is always set. */
  workspaceId?: string;
  workspaceName?: string;
  startedAt?: number | null;
  endedAt?: number | null;
  systemStats?: TrainingSystemStats | null;
  createdAt: number;
}

export interface TrainingLogLine {
  line: number;
  text: string;
}

export interface TrainingLossPoint {
  step: number;
  epoch: number;
  loss: number;
}

export interface TrainingSystemStats {
  deviceName: string;
  vramUsed: number;
  vramTotal: number;
  vramPeak: number;
  ramUsed: number;
  ramTotal: number;
  ramPeak: number;
  diskUsed: number;
  diskTotal: number;
  diskFree: number;
  gpuTemp?: number;
  cpuTemp?: number;
  gpuFan?: number;
  fanRpm?: number;
  gpuUtil?: number;
  gpuPower?: number;
  gpuPowerLimit?: number;
  updatedAt: number;
}

export interface TrainingJobTelemetry {
  stage: string;
  speedText: string;
  etaText: string;
  percent: number;
  lossHistory: TrainingLossPoint[];
  systemStats?: TrainingSystemStats | null;
  updatedAt: number;
  step?: number;
  totalSteps?: number;
  epoch?: number;
  epochs?: number;
  loss?: number;
  lr?: string;
  speedItPerSec?: number;
  etaSec?: number;
}

export interface TrainingJobLogsResponse {
  jobId: string;
  phase: TrainingPhase | string;
  running: boolean;
  blocked: boolean;
  reason: string;
  error: string;
  lines: TrainingLogLine[];
  next: number;
  totalBuffered: number;
  telemetry: TrainingJobTelemetry;
}

export interface RemoteTrainingRun {
  id: string;
  serverId: string;
  serverName: string;
  serverUrl: string;
  gpu: string;
  state: string;
  stage: string;
  loraName: string;
  datasetName: string;
  family: string;
  trainMode: 't2i' | 'i2i';
  rank: number;
  epochs: number;
  currentEpoch: number;
  step: number;
  totalSteps: number;
  percent: number;
  loss: number;
  lr: string;
  speedItPerSec: number;
  speedText: string;
  etaSec: number;
  etaText: string;
  megapixels: string;
  matchedJobId: string | null;
  samples: TrainingSample[];
  startedAt: number;
}

export interface RemoteTrainingHistoryRun {
  id: string;
  serverId: string;
  serverName: string;
  serverUrl: string;
  loraName: string;
  datasetName: string;
  family: string;
  trainMode: 't2i' | 'i2i';
  rank: number;
  epochs: number;
  currentEpoch: number;
  megapixels: string;
  loss: number | null;
  result: string;
  canContinue: boolean;
  startedAt: number;
  endedAt: number;
}

export interface RemoteTrainingSnapshot {
  activeRuns: RemoteTrainingRun[];
  historyRuns: RemoteTrainingHistoryRun[];
  servers: Array<{ id: string; name: string; online: boolean; error?: string }>;
}

export interface AgentToolCall {
  id: string;
  tool: string;
  argsSummary: string;
  status: 'running' | 'done';
  resultSummary: string;
}

export interface AgentMessage {
  id: string;
  role: 'user' | 'agent';
  text: string;
  thinking?: string;
  toolCalls?: AgentToolCall[];
  createdAt: number;
}

export interface AgentSession {
  id: string;
  title: string;
  model: string;
  messages: AgentMessage[];
  updatedAt: number;
}

export interface ContextMenuState {
  open: boolean;
  x: number;
  y: number;
  targetType: 'asset' | 'collection' | 'sidebar-collection' | 'multi' | 'canvas' | 'archive';
  targetId?: string;
}

export interface DragState {
  active: boolean;
  assetIds: string[];
  startX: number;
  startY: number;
  currentX: number;
  currentY: number;
  dropTargetType: 'collection' | 'prompt' | null;
  dropTargetId: string | null;
  copyMode?: boolean;
}

export interface MarqueeState {
  active: boolean;
  startX: number;
  startY: number;
  currentX: number;
  currentY: number;
  additive: boolean;
}

export interface ImportFolderCandidate {
  id: string;
  kind: 'raw' | 'dataset';
  name: string;
  path: string;
  imageCount: number;
  captionedCount: number;
  triggerWord: string;
  datasetType: 't2i' | 'i2i';
  scheme: DatasetScheme;
  captionMode: CaptionMode;
  hasHr: boolean;
  previewUrls: string[];
  alreadyImported: boolean;
}

export interface ImportTrainingCandidate {
  id: string;
  loraName: string;
  datasetName: string;
  status: string;
  epochs: number;
  family: string;
  createdAt: number;
  sampleCount: number;
  alreadyImported: boolean;
}

export interface ImportServerCandidate {
  id: string;
  kind: ServerKind;
  name: string;
  url: string;
  gpu: string | null;
  modelName: string | null;
  hasSecret: boolean;
  alreadyImported: boolean;
}

export interface ImportScanResult {
  sourceRoot: string;
  folders: ImportFolderCandidate[];
  trainingJobs: ImportTrainingCandidate[];
  servers: ImportServerCandidate[];
}

export interface ImportExecutePayload {
  sources: Array<{ kind: 'raw' | 'dataset'; name: string; targetName?: string }>;
  customFolderPath?: string;
  customCollectionName?: string;
  trainingJobIds: string[];
  serverIds: string[];
}

export type PairingSide = 'start' | 'end';

export interface PairingPairItem {
  id: string;
  pairNumber: string;
  pairIndex: number;
  startAsset: MediaAsset;
  endAsset: MediaAsset;
  instruction: string;
  ratioDiffPct: number;
  ratioCompatible: boolean;
  createdAt: number;
  sourceCollectionId?: string;
  sourceCollectionName?: string;
  isInherited?: boolean;
}

export interface PairingProjectSummary {
  collection: CollectionItem;
  startPoolCount: number;
  endPoolCount: number;
  pairCount: number;
  coverUrl: string | null;
}

export interface I2IPairRef {
  id: string;
  collectionId: string;
  pairNumber: string;
  pairIndex: number;
  startAssetId: string;
  endAssetId: string;
  instruction: string;
  createdAt: number;
}

export interface ResolvedI2IPair {
  id: string;
  pairNumber: string;
  pairIndex: number;
  startAsset: MediaAsset;
  endAsset: MediaAsset;
  instruction: string;
  sourceCollectionId?: string;
  sourceCollectionName?: string;
  isInherited?: boolean;
}

export interface PairingState {
  collection: CollectionItem;
  isMerged?: boolean;
  linkedPoolI2i?: boolean;
  startPoolCollectionId?: string | null;
  endPoolCollectionId?: string | null;
  sourceCollectionIds?: string[];
  endInstructions?: Record<string, string>;
  startPool: MediaAsset[];
  endPool: MediaAsset[];
  pairs: PairingPairItem[];
  endPairCounts: Record<string, number>;
  counts: {
    startTotal: number;
    endTotal: number;
    startUnpaired: number;
    endUnpaired: number;
    endUsed: number;
    endAvailable: number;
    paired: number;
    ownPaired?: number;
    inheritedPaired?: number;
  };
  createdPairId?: string;
}

export interface UpscaleJobState {
  id: string;
  status: 'running' | 'canceling' | 'completed' | 'partial' | 'canceled' | 'failed';
  scale: '2x' | '4x';
  engine: string;
  total: number;
  completed: number;
  failed: number;
  pendingIds: string[];
  completedIds: string[];
  failedIds: string[];
  currentAssetId: string | null;
  currentAssetTitle: string;
  currentStage: string;
  currentPercent: number;
  error: string;
  startedAt: number;
  updatedAt: number;
}
