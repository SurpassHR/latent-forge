import type {
  AgentContext,
  AgentSession,
  AgentSessionSummary,
  AgentStatus,
  AgentStreamEvent,
  ComfyStatus,
  CropSaveResult,
  DatasetDetail,
  DatasetSummary,
  FizgigConnectionInput,
  FizgigOutputRun,
  FizgigState,
  FizgigTrainInput,
  FizgigTrainResult,
  ImportResult,
  JobEvent,
  JobSnapshot,
  JobSummary,
  NormalizeResponse,
  PackResponse,
  PresetResponse,
  RawListing,
  ReviewSession,
  StageStartResponse,
  TrainingApproveInput,
  TrainingEnqueueInput,
  TrainingQueueSummary,
  TrainingSample,
  UiSettings,
  UpscaleStatus,
} from './types';

export interface JobStream {
  close(): void;
}

export interface JobStreamHandlers {
  onEvent(event: JobEvent): void;
  onState?(state: 'open' | 'closed' | 'reconnecting'): void;
}

export interface AgentStreamHandlers {
  onEvent(event: AgentStreamEvent): void;
  onState?(state: 'open' | 'closed' | 'reconnecting'): void;
}

export interface CreateJobInput {
  name: string;
  sources: Array<{ name: string; tags: string }>;
  limit: number;
  ratings: string;
  mode: string;
  trigger: string;
  upscale: boolean;
}

export interface StudioDataSource {
  readonly mode: 'api' | 'preview';
  listDatasets(): Promise<DatasetSummary[]>;
  getDataset(name: string): Promise<DatasetDetail>;
  thumbUrl(url: string, version?: number | string, width?: number): string;
  listJobs(): Promise<JobSummary[]>;
  getJob(jobId: string): Promise<JobSnapshot>;
  getReview(jobId: string): Promise<ReviewSession>;
  findReviewJob(name: string): Promise<JobSummary | null>;
  getSettings(): Promise<UiSettings>;
  saveSettings(settings: UiSettings): Promise<void>;
  getPresets(): Promise<PresetResponse>;
  getServerStatus(): Promise<{ running: boolean }>;
  getVersion(): Promise<{ version: string }>;

  createJob(input: CreateJobInput): Promise<{ id: string }>;
  rejectFiles(jobId: string, files: string[]): Promise<{ rejected: string[] }>;
  restoreFiles(jobId: string, files: string[]): Promise<{ restored: string[] }>;
  cropReviewItem(
    jobId: string,
    file: string,
    box: { x: number; y: number; w: number; h: number },
  ): Promise<CropSaveResult>;
  restoreReviewCrop(jobId: string, file: string): Promise<void>;
  setReviewPreset(jobId: string, preset: string): Promise<void>;
  markCropDone(jobId: string): Promise<void>;
  submitReview(jobId: string, action: 'approve' | 'refetch'): Promise<void>;
  parkJob(jobId: string): Promise<void>;
  cancelJob(jobId: string): Promise<void>;
  extractEvenFrames(jobId: string, file: string, count: number): Promise<string[]>;

  getRawListing(name: string): Promise<RawListing>;
  cropRawItem(
    name: string,
    file: string,
    box: { x: number; y: number; w: number; h: number },
  ): Promise<CropSaveResult>;
  restoreRawCrop(name: string, file: string): Promise<void>;

  updateCaption(name: string, file: string, caption: string): Promise<void>;
  recaptionItem(name: string, file: string): Promise<{ caption: string }>;
  deleteItem(name: string, file: string): Promise<void>;
  uploadItems(name: string, files: File[]): Promise<void>;
  startCaption(name: string, mode: string, force: boolean): Promise<StageStartResponse>;
  startFetch(name: string, count: number): Promise<StageStartResponse>;
  getUpscaleStatus(name: string): Promise<UpscaleStatus>;
  startUpscale(
    name: string,
    input: { preset?: string; base_url?: string; workflow?: string; force?: boolean },
  ): Promise<StageStartResponse>;
  getComfyStatus(url: string): Promise<ComfyStatus>;
  normalizeDataset(name: string, preset: string): Promise<NormalizeResponse>;
  createPack(name: string, preset: string): Promise<PackResponse>;
  rebuildDataset(name: string): Promise<void>;
  recoverDataset(name: string, trigger: string): Promise<StageStartResponse>;
  deleteDataset(name: string, raw: boolean): Promise<void>;
  discardRaw(name: string): Promise<void>;
  exportUrl(name: string, trigger: string): string;
  importDataset(files: File[], name: string, trigger: string): Promise<ImportResult>;

  getFizgig(): Promise<FizgigState>;
  saveFizgig(input: FizgigConnectionInput): Promise<FizgigState>;
  uploadFizgigDataset(name: string): Promise<{ ok: boolean; name: string; folder?: string; dataset?: unknown }>;
  startFizgigTraining(input: FizgigTrainInput): Promise<FizgigTrainResult>;
  getFizgigRun(since?: number): Promise<{ run: FizgigState['run']; logs: Array<{ line: number; text: string }>; next: number }>;
  stopFizgigTraining(): Promise<void>;
  getFizgigOutputs(): Promise<{ runs: FizgigOutputRun[]; folders: string[] }>;
  fizgigDownloadUrl(path: string): string;

  getTrainingQueue(): Promise<TrainingQueueSummary>;
  enqueueTraining(input: TrainingEnqueueInput): Promise<TrainingQueueSummary>;
  approveTraining(jobId: string, input?: TrainingApproveInput): Promise<TrainingQueueSummary>;
  stopTraining(jobId: string): Promise<TrainingQueueSummary>;
  retryTraining(jobId: string): Promise<TrainingQueueSummary>;
  removeTraining(jobId: string): Promise<TrainingQueueSummary>;
  getTrainingSamples(jobId: string): Promise<{ job_id: string; items: TrainingSample[] }>;
  trainingSampleUrl(jobId: string, path: string): string;

  getAgentStatus(): Promise<AgentStatus>;
  listAgentSessions(limit?: number): Promise<AgentSessionSummary[]>;
  createAgentSession(context: AgentContext, title?: string): Promise<AgentSession>;
  getAgentSession(sessionId: string): Promise<AgentSession>;
  sendAgentMessage(sessionId: string, text: string, context: AgentContext): Promise<AgentSession>;
  cancelAgentTurn(sessionId: string): Promise<AgentSession>;
  openAgentStream(sessionId: string, handlers: AgentStreamHandlers): JobStream;

  openJobStream(jobId: string, handlers: JobStreamHandlers): JobStream;
}
