import type {
  AgentContext,
  AgentMcpCatalog,
  AgentModelCatalog,
  AgentAuthConfig,
  AgentAuthInput,
  AgentSession,
  AgentSessionSummary,
  AgentStatus,
  ModelProvider,
  ModelProviderInput,
  ModelProviderSettings,
  ModelSelection,
  AgentStreamEvent,
  BulkDeleteDatasetsResult,
  CaptionBackendInput,
  CaptionModelCatalog,
  CaptionModelsInput,
  CaptionBackendState,
  CaptionInstanceInput,
  CaptionInstances,
  ModalInstanceCheck,
  ModalInstanceInput,
  ModalInstances,
  CaptionStatus,
  CaptionTestResult,
  ComfyStatus,
  ComfyUIConfig,
  ComfyInstanceInput,
  CropStatus,
  CropSaveResult,
  DatasetDetail,
  DatasetDuplicateResult,
  DatasetSyncResult,
  I2iCaptionResponse,
  I2iImportResult,
  I2iFromCollectionsInput,
  I2iPairCaptionInput,
  DatasetConfigInput,
  DatasetConfigResult,
  ServerInfo,
  DatasetSummary,
  FizgigConnectionInput,
  FizgigInstanceInput,
  FizgigInstances,
  FizgigOutputRun,
  FizgigProcessConfig,
  FizgigProcessStatus,
  FizgigState,
  FizgigTrainInput,
  FizgigTrainResult,
  ImportResult,
  JobEvent,
  JobSnapshot,
  JobSummary,
  MergeDatasetsResult,
  ModalRuntimeInput,
  ModalRuntimeStatus,
  NormalizeResponse,
  PackResponse,
  PresetResponse,
  RestartServerResult,
  RawImportResult,
  RawListing,
  ReviewDuplicateResult,
  ReviewExportDirectoryResult,
  ReviewFolderMoveResult,
  ReviewFoldersState,
  ReviewSession,
  SamplePromptResult,
  SamplePromptsInput,
  SchemeResponse,
  StageStartResponse,
  TrainingApproveInput,
  TrainingContinueInput,
  TrainingEnqueueInput,
  TrainingQueueSummary,
  TrainingSample,
  UiSettings,
  UpscaleStatus,
  Workflow,
  WorkflowStartInput,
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
  scheme?: string;
  upscale: boolean;
}

export interface StudioDataSource {
  readonly mode: 'api' | 'preview';
  listDatasets(): Promise<DatasetSummary[]>;
  getDataset(name: string): Promise<DatasetDetail>;
  createI2iDataset(input: { name: string; trigger?: string; scheme?: string; series?: string; edit_instruction?: string; caption_mode?: string }): Promise<DatasetDetail>;
  createT2iDataset(input: { name: string; trigger?: string; scheme?: string; series?: string; caption_mode?: string }): Promise<DatasetDetail>;
  createI2iFromCollections(input: I2iFromCollectionsInput): Promise<DatasetDetail & { warnings?: string[] }>;
  addI2iCollections(name: string, start: string, end: string): Promise<DatasetDetail & { warnings?: string[] }>;
  importIntoDataset(name: string, files: File[], trigger: string): Promise<ImportResult>;
  importI2iSide(name: string, side: 'start' | 'end', files: File[]): Promise<I2iImportResult>;
  removeI2iInbox(name: string, side: 'start' | 'end', file: string): Promise<DatasetDetail>;
  addI2iPair(name: string, start: string, end: string): Promise<DatasetDetail>;
  removeI2iPair(name: string, pairId: string): Promise<DatasetDetail>;
  updateI2iPairCaption(name: string, pairId: string, input: I2iPairCaptionInput): Promise<DatasetDetail>;
  finalizeI2i(name: string): Promise<DatasetDetail>;
  startI2iCaption(name: string, input: {
    side: 'both' | 'start' | 'end'; mode?: string; force?: boolean;
    analyze?: boolean; dry_run?: boolean; skip_degenerate?: boolean;
    template_pool?: string[]; instructions?: Record<string, string>;
    per_template?: Record<string, string[]>; assignment?: Record<string, string>;
    keep_clause_prob?: number; seed?: number; max_words?: number;
    language?: string; banned_words?: string[]; preview_pairs?: string[];
  }): Promise<I2iCaptionResponse>;
  buildI2i(name: string): Promise<DatasetDetail>;
  updateDatasetConfig(name: string, input: DatasetConfigInput): Promise<DatasetConfigResult>;
  thumbUrl(url: string, version?: number | string, width?: number): string;
  listJobs(): Promise<JobSummary[]>;
  getJob(jobId: string): Promise<JobSnapshot>;
  getReview(jobId: string): Promise<ReviewSession>;
  duplicateReviewItem(jobId: string, file: string): Promise<ReviewDuplicateResult>;
  getReviewFolders(name: string): Promise<ReviewFoldersState>;
  createReviewFolder(name: string, folderName: string): Promise<ReviewFoldersState>;
  renameReviewFolder(name: string, folderId: string, folderName: string): Promise<ReviewFoldersState>;
  deleteReviewFolder(name: string, folderId: string): Promise<ReviewFoldersState>;
  moveReviewItems(name: string, files: string[], folderId: string | null): Promise<ReviewFolderMoveResult>;
  exportReviewZip(name: string, files: string[], jobId?: string): Promise<{ blob: Blob; filename: string }>;
  exportReviewDirectory(name: string, files: string[], targetDir: string, jobId?: string): Promise<ReviewExportDirectoryResult>;
  findReviewJob(name: string): Promise<JobSummary | null>;
  getSettings(): Promise<UiSettings>;
  saveSettings(settings: UiSettings): Promise<void>;
  getPresets(): Promise<PresetResponse>;
  getSchemes(): Promise<SchemeResponse>;
  getServerStatus(): Promise<{ running: boolean }>;
  getVersion(): Promise<ServerInfo>;
  restartServer(): Promise<RestartServerResult>;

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
  rejectRawFiles(name: string, files: string[]): Promise<{ ok: boolean; name: string; rejected: string[]; changed: string[]; rejected_count: number; images: number }>;
  restoreRawFiles(name: string, files: string[]): Promise<{ ok: boolean; name: string; rejected: string[]; restored: string[]; changed: string[]; rejected_count: number; images: number }>;
  duplicateDatasetItem(name: string, file: string): Promise<DatasetDuplicateResult>;
  importRawImages(name: string, files: File[], origin: 'picker' | 'drop' | 'paste'): Promise<RawImportResult>;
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
  getComfyConfig(): Promise<ComfyUIConfig>;
  saveComfyConfig(input: Partial<ComfyUIConfig> & { proxy_token?: string | null }): Promise<ComfyUIConfig>;
  createComfyInstance(input: ComfyInstanceInput & { url: string }): Promise<ComfyUIConfig>;
  updateComfyInstance(instanceId: string, input: ComfyInstanceInput): Promise<ComfyUIConfig>;
  deleteComfyInstance(instanceId: string): Promise<ComfyUIConfig>;
  selectComfyInstance(instanceId: string): Promise<ComfyUIConfig>;
  testComfyInstance(instanceId: string, timeout?: number): Promise<ComfyStatus>;
  testComfyConfig(input: { url?: string; proxy_token?: string | null }): Promise<ComfyStatus>;
  getCropStatus(name: string): Promise<CropStatus>;
  cropUpscaledItem(name: string, file: string, box: { x: number; y: number; w: number; h: number }): Promise<CropSaveResult>;
  restoreUpscaledCrop(name: string, file: string): Promise<void>;
  skipUpscaledCrop(name: string, file: string): Promise<void>;
  finishCrop(name: string): Promise<{ ok: boolean; done: boolean; files: number }>;
  normalizeDataset(name: string, preset: string): Promise<NormalizeResponse>;
  createPack(name: string, preset: string): Promise<PackResponse>;
  rebuildDataset(name: string): Promise<void>;
  syncPending(name: string): Promise<DatasetSyncResult>;
  recoverDataset(name: string, trigger: string): Promise<StageStartResponse>;
  deleteDataset(name: string, raw: boolean): Promise<void>;
  bulkDeleteDatasets(names: string[], raw: boolean, cancelReview?: boolean): Promise<BulkDeleteDatasetsResult>;
  mergeDatasets(input: {
    names: string[]; name: string; trigger: string;
    overwrite?: boolean; delete_sources?: boolean;
  }): Promise<MergeDatasetsResult>;
  discardRaw(name: string, cancelReview?: boolean): Promise<void>;
  hfDownloadCommand(repo: string, path: string, tool?: 'curl' | 'wget' | 'aria2c'):
    Promise<{ command: string; url: string; file: string; tool?: string }>;
  exportUrl(name: string, trigger: string): string;
  importDataset(files: File[], name: string, trigger: string, series?: string): Promise<ImportResult>;

  getFizgig(): Promise<FizgigState>;
  saveFizgig(input: FizgigConnectionInput): Promise<FizgigState>;
  getFizgigInstances(): Promise<FizgigInstances>;
  createFizgigInstance(input: FizgigInstanceInput): Promise<FizgigInstances>;
  updateFizgigInstance(instanceId: string, input: FizgigInstanceInput): Promise<FizgigInstances>;
  deleteFizgigInstance(instanceId: string): Promise<FizgigInstances>;
  selectFizgigInstance(instanceId: string): Promise<FizgigInstances>;
  testFizgigInstance(instanceId: string, timeout?: number): Promise<{ reachable: boolean; url: string; detail: string }>;
  getFizgigProcess(): Promise<FizgigProcessStatus>;
  saveFizgigProcess(input: Partial<FizgigProcessConfig>): Promise<FizgigProcessStatus>;
  startFizgigProcess(): Promise<FizgigProcessStatus>;
  stopFizgigProcess(): Promise<FizgigProcessStatus>;
  uploadFizgigDataset(name: string): Promise<{ ok: boolean; name: string; folder?: string; dataset?: unknown }>;
  startFizgigTraining(input: FizgigTrainInput): Promise<FizgigTrainResult>;
  getFizgigRun(since?: number): Promise<{ run: FizgigState['run']; logs: Array<{ line: number; text: string }>; next: number }>;
  stopFizgigTraining(): Promise<void>;
  getFizgigOutputs(): Promise<{ runs: FizgigOutputRun[]; folders: string[] }>;
  fizgigDownloadUrl(path: string): string;

  getModalRuntime(): Promise<ModalRuntimeStatus>;
  saveModalRuntime(input: ModalRuntimeInput): Promise<ModalRuntimeStatus>;
  startModalRuntime(): Promise<ModalRuntimeStatus>;
  stopModalRuntime(): Promise<ModalRuntimeStatus>;
  getModalInstances(): Promise<ModalInstances>;
  createModalInstance(input: ModalInstanceInput): Promise<ModalInstances>;
  updateModalInstance(instanceId: string, input: ModalInstanceInput): Promise<ModalInstances>;
  deleteModalInstance(instanceId: string): Promise<ModalInstances>;
  selectModalInstance(instanceId: string): Promise<ModalInstances>;
  checkModalInstance(instanceId: string): Promise<ModalInstanceCheck>;

  getCaptionBackend(): Promise<CaptionBackendState>;
  saveCaptionBackend(input: CaptionBackendInput): Promise<CaptionBackendState>;
  testCaptionBackend(): Promise<CaptionTestResult>;
  startCaptionBackend(): Promise<CaptionBackendState>;
  stopCaptionBackend(): Promise<CaptionStatus>;
  getCaptionInstances(): Promise<CaptionInstances>;
  discoverCaptionModels(input: CaptionModelsInput): Promise<CaptionModelCatalog>;
  createCaptionInstance(input: CaptionInstanceInput): Promise<CaptionInstances>;
  updateCaptionInstance(instanceId: string, input: CaptionInstanceInput): Promise<CaptionInstances>;
  deleteCaptionInstance(instanceId: string): Promise<CaptionInstances>;
  selectCaptionInstance(instanceId: string): Promise<CaptionInstances>;
  testCaptionInstance(instanceId: string): Promise<CaptionTestResult>;

  getTrainingQueue(): Promise<TrainingQueueSummary>;
  enqueueTraining(input: TrainingEnqueueInput): Promise<TrainingQueueSummary>;
  generateSamplePrompts(input: SamplePromptsInput): Promise<SamplePromptResult>;
  approveTraining(jobId: string, input?: TrainingApproveInput): Promise<TrainingQueueSummary>;
  continueTraining(jobId: string, input: TrainingContinueInput): Promise<TrainingQueueSummary>;
  stopTraining(jobId: string): Promise<TrainingQueueSummary>;
  retryTraining(jobId: string): Promise<TrainingQueueSummary>;
  removeTraining(jobId: string): Promise<TrainingQueueSummary>;
  getTrainingSamples(jobId: string): Promise<{ job_id: string; items: TrainingSample[]; error?: string }>;
  trainingSampleUrl(jobId: string, path: string): string;

  listWorkflows(): Promise<Workflow[]>;
  getWorkflow(workflowId: string): Promise<Workflow>;
  startWorkflow(input: WorkflowStartInput): Promise<Workflow>;
  resumeWorkflow(workflowId: string, confirmSpend?: boolean): Promise<Workflow>;
  approveWorkflowTest(workflowId: string, input?: { epochs?: number; megapixels?: string }): Promise<Workflow>;
  cancelWorkflow(workflowId: string): Promise<Workflow>;
  retryWorkflow(workflowId: string): Promise<Workflow>;
  releaseWorkflowGate(workflowId: string, nodeId: string, decision?: 'approve' | 'reject'): Promise<Workflow>;
  retryWorkflowNode(workflowId: string, nodeId: string): Promise<Workflow>;

  getAgentStatus(): Promise<AgentStatus>;
  listAgentMcp(): Promise<AgentMcpCatalog>;
  listAgentModels(): Promise<AgentModelCatalog>;
  getAgentAuth(): Promise<AgentAuthConfig>;
  saveAgentAuth(input: AgentAuthInput): Promise<AgentAuthConfig>;
  clearAgentAuth(providerId: string): Promise<AgentAuthConfig>;
  saveAgentModel(selection: ModelSelection): Promise<AgentModelCatalog>;
  clearAgentModel(): Promise<AgentModelCatalog>;
  listAgentSessions(limit?: number): Promise<AgentSessionSummary[]>;
  createAgentSession(context: AgentContext, title?: string): Promise<AgentSession>;
  getAgentSession(sessionId: string): Promise<AgentSession>;
  renameAgentSession(sessionId: string, title: string): Promise<AgentSession>;
  deleteAgentSession(sessionId: string): Promise<void>;
  sendAgentMessage(sessionId: string, text: string, context: AgentContext): Promise<AgentSession>;
  getModelSettings(providerId?: string, refresh?: boolean): Promise<ModelProviderSettings>;
  saveModelSettings(selection: ModelSelection): Promise<ModelProviderSettings>;
  listModelProviders(): Promise<ModelProvider[]>;
  createModelProvider(input: ModelProviderInput): Promise<ModelProvider>;
  updateModelProvider(providerId: string, input: ModelProviderInput): Promise<ModelProvider>;
  deleteModelProvider(providerId: string): Promise<void>;
  testModelProvider(providerId: string): Promise<{ ok: boolean; [key: string]: unknown }>;
  cancelAgentTurn(sessionId: string): Promise<AgentSession>;
  openAgentStream(sessionId: string, handlers: AgentStreamHandlers): JobStream;

  openJobStream(jobId: string, handlers: JobStreamHandlers): JobStream;
}
