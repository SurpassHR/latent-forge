import type {
  AgentContext,
  AgentMcpCatalog,
  AgentModelCatalog,
  AgentAuthConfig,
  AgentAuthInput,
  AgentSession,
  AgentSessionSummary,
  AgentStatus,
  AgentStreamEvent,
  BulkDeleteDatasetsResult,
  ModelProvider,
  ModelProviderInput,
  ModelProviderSettings,
  ModelSelection,
  CaptionBackendInput,
  CaptionModelCatalog,
  CaptionModelsInput,
  CaptionBackendState,
  CaptionInstanceInput,
  CaptionInstances,
  CaptionStatus,
  CaptionTestResult,
  ComfyStatus,
  ComfyUIConfig,
  CropStatus,
  ComfyInstanceInput,
  CropSaveResult,
  DatasetDetail,
  DatasetDuplicateResult,
  DatasetSyncResult,
  DatasetConfigInput,
  DatasetConfigResult,
  DatasetSummary,
  FizgigConnectionInput,
  FizgigOutputRun,
  FizgigProcessConfig,
  FizgigProcessStatus,
  FizgigState,
  ModalInstanceCheck,
  ModalInstanceInput,
  ModalInstances,
  FizgigTrainInput,
  FizgigInstanceInput,
  FizgigInstances,
  FizgigTrainResult,
  ImportResult,
  ServerInfo,
  I2iCaptionResponse,
  I2iImportResult,
  I2iFromCollectionsInput,
  I2iPairCaptionInput,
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
import type {
  AgentStreamHandlers,
  CreateJobInput,
  JobStream,
  JobStreamHandlers,
  StudioDataSource,
} from './source';

export class StudioApiError extends Error {
  status: number;
  payload: Record<string, unknown>;

  constructor(message: string, status: number, payload: Record<string, unknown> = {}) {
    super(message);
    this.name = 'StudioApiError';
    this.status = status;
    this.payload = payload;
  }
}

async function request<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await fetch(url, init);
  const contentType = response.headers.get('content-type') || '';
  const body = contentType.includes('application/json')
    ? await response.json()
    : await response.text();
  if (!response.ok) {
    const payload = typeof body === 'object' && body ? body as Record<string, unknown> : {};
    const message = payload.error
      ? String(payload.error)
      : `请求失败（${response.status}）`;
    throw new StudioApiError(message, response.status, payload);
  }
  return body as T;
}

function json<T>(url: string, method: string, body?: unknown): Promise<T> {
  return request<T>(url, {
    method,
    headers: body === undefined ? undefined : { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
}

function pathPart(value: string): string {
  return encodeURIComponent(value);
}

class ApiStudioDataSource implements StudioDataSource {
  readonly mode = 'api' as const;

  listDatasets() {
    return request<DatasetSummary[]>('/api/datasets');
  }
  getDataset(name: string) {
    return request<DatasetDetail>(`/api/datasets/${pathPart(name)}`);
  }
  createI2iDataset(input: { name: string; trigger?: string; scheme?: string; series?: string; edit_instruction?: string; caption_mode?: string }) {
    return json<DatasetDetail>('/api/datasets', 'POST', { ...input, type: 'i2i' });
  }
  createT2iDataset(input: { name: string; trigger?: string; scheme?: string; series?: string; caption_mode?: string }) {
    return json<DatasetDetail>('/api/datasets', 'POST', { ...input, type: 't2i' });
  }
  createI2iFromCollections(input: I2iFromCollectionsInput) {
    return json<DatasetDetail & { warnings?: string[] }>(
      '/api/datasets/i2i/from-collections', 'POST', input,
    );
  }
  addI2iCollections(name: string, start: string, end: string) {
    return json<DatasetDetail & { warnings?: string[] }>(
      `/api/datasets/${pathPart(name)}/i2i/from-collections`, 'POST', { start, end },
    );
  }
  async importIntoDataset(name: string, files: File[], trigger: string) {
    const form = new FormData();
    files.forEach((file) => form.append('files', file,
      (file as File & { webkitRelativePath?: string }).webkitRelativePath || file.name));
    form.append('trigger', trigger);
    return request<ImportResult>(`/api/datasets/${pathPart(name)}/import/upload`, {
      method: 'POST', body: form,
    });
  }
  async importI2iSide(name: string, side: 'start' | 'end', files: File[]) {
    const form = new FormData();
    files.forEach((file) => form.append('files', file,
      (file as File & { webkitRelativePath?: string }).webkitRelativePath || file.name));
    return request<I2iImportResult>(
      `/api/datasets/${pathPart(name)}/i2i/import?side=${side}`,
      { method: 'POST', body: form },
    );
  }
  removeI2iInbox(name: string, side: 'start' | 'end', file: string) {
    return request<DatasetDetail>(
      `/api/datasets/${pathPart(name)}/i2i/inbox/${side}/${pathPart(file)}`,
      { method: 'DELETE' },
    );
  }
  addI2iPair(name: string, start: string, end: string) {
    return json<DatasetDetail>(`/api/datasets/${pathPart(name)}/i2i/pairs`, 'POST', { start, end });
  }
  removeI2iPair(name: string, pairId: string) {
    return request<DatasetDetail>(`/api/datasets/${pathPart(name)}/i2i/pairs/${pathPart(pairId)}`,
      { method: 'DELETE' });
  }
  updateI2iPairCaption(name: string, pairId: string, input: I2iPairCaptionInput) {
    return json<DatasetDetail>(`/api/datasets/${pathPart(name)}/i2i/pairs/${pathPart(pairId)}`,
      'PATCH', input);
  }
  finalizeI2i(name: string) {
    return json<DatasetDetail>(`/api/datasets/${pathPart(name)}/i2i/finalize`, 'POST', {});
  }
  startI2iCaption(name: string, input: {
    side: 'both' | 'start' | 'end'; mode?: string; force?: boolean;
    analyze?: boolean; dry_run?: boolean; skip_degenerate?: boolean;
    template_pool?: string[]; instructions?: Record<string, string>;
    per_template?: Record<string, string[]>; assignment?: Record<string, string>;
    keep_clause_prob?: number; seed?: number; max_words?: number;
    language?: string; banned_words?: string[]; preview_pairs?: string[];
  }) {
    return json<I2iCaptionResponse>(`/api/datasets/${pathPart(name)}/i2i/caption`, 'POST', input);
  }
  buildI2i(name: string) {
    return json<DatasetDetail>(`/api/datasets/${pathPart(name)}/i2i/build`, 'POST', {});
  }
  updateDatasetConfig(name: string, input: DatasetConfigInput) {
    return json<DatasetConfigResult>(`/api/datasets/${pathPart(name)}/config`, 'PATCH', input);
  }
  thumbUrl(url: string, version?: number | string, width = 360) {
    if (!url.startsWith('/data/')) return url;
    const [path, query = ''] = url.split('?');
    const params = new URLSearchParams({
      path: path.slice('/data/'.length),
      w: String(width),
    });
    const existing = new URLSearchParams(query).get('v');
    const stamp = version ?? existing;
    if (stamp !== undefined && stamp !== null && stamp !== '') params.set('v', String(stamp));
    return `/api/thumb?${params.toString()}`;
  }
  listJobs() {
    return request<JobSummary[]>('/api/jobs');
  }
  getJob(jobId: string) {
    return request<JobSnapshot>(`/api/jobs/${pathPart(jobId)}`);
  }
  getReview(jobId: string) {
    return request<ReviewSession>(`/api/jobs/${pathPart(jobId)}/review`);
  }
  duplicateReviewItem(jobId: string, file: string) {
    return json<ReviewDuplicateResult>(
      `/api/jobs/${pathPart(jobId)}/review/${pathPart(file)}/duplicate`,
      'POST',
      {},
    );
  }
  getReviewFolders(name: string) {
    return request<ReviewFoldersState>(`/api/review/${pathPart(name)}/folders`);
  }
  createReviewFolder(name: string, folderName: string) {
    return json<ReviewFoldersState>(
      `/api/review/${pathPart(name)}/folders`, 'POST', { name: folderName });
  }
  renameReviewFolder(name: string, folderId: string, folderName: string) {
    return json<ReviewFoldersState>(
      `/api/review/${pathPart(name)}/folders/${pathPart(folderId)}`,
      'PATCH', { name: folderName });
  }
  deleteReviewFolder(name: string, folderId: string) {
    return request<ReviewFoldersState>(
      `/api/review/${pathPart(name)}/folders/${pathPart(folderId)}`,
      { method: 'DELETE' });
  }
  moveReviewItems(name: string, files: string[], folderId: string | null) {
    return json<ReviewFolderMoveResult>(
      `/api/review/${pathPart(name)}/folders/move`, 'POST',
      { files, folder_id: folderId });
  }
  async exportReviewZip(name: string, files: string[], jobId = '') {
    const response = await fetch(`/api/review/${pathPart(name)}/export.zip`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ files, job_id: jobId }),
    });
    if (!response.ok) {
      const contentType = response.headers.get('content-type') || '';
      const body = contentType.includes('application/json')
        ? await response.json()
        : await response.text();
      const payload = typeof body === 'object' && body ? body as Record<string, unknown> : {};
      throw new StudioApiError(
        payload.error ? String(payload.error) : `请求失败（${response.status}）`,
        response.status,
        payload,
      );
    }
    const disposition = response.headers.get('content-disposition') || '';
    const encoded = /filename\*=UTF-8''([^;]+)/i.exec(disposition)?.[1];
    const plain = /filename="?([^";]+)"?/i.exec(disposition)?.[1];
    let filename = 'review_export.zip';
    try {
      filename = encoded ? decodeURIComponent(encoded) : plain || filename;
    } catch {
      filename = plain || filename;
    }
    return { blob: await response.blob(), filename };
  }
  exportReviewDirectory(name: string, files: string[], targetDir: string, jobId = '') {
    return json<ReviewExportDirectoryResult>(
      `/api/review/${pathPart(name)}/export`, 'POST',
      { files, target_dir: targetDir, job_id: jobId },
    );
  }
  async findReviewJob(name: string) {
    const jobs = await this.listJobs();
    return jobs.find((job) => job.name === name && job.status === 'review')
      ?? jobs.find((job) => job.name === name)
      ?? null;
  }
  getSettings() {
    return request<UiSettings>('/api/settings');
  }
  async saveSettings(settings: UiSettings) {
    await json('/api/settings', 'PUT', settings);
  }
  getPresets() {
    return request<PresetResponse>('/api/presets');
  }
  getSchemes() {
    return request<SchemeResponse>('/api/schemes');
  }
  getServerStatus() {
    return request<{ running: boolean }>('/api/server');
  }
  getVersion() {
    return request<ServerInfo>('/api/version');
  }
  restartServer() {
    return json<RestartServerResult>('/api/restart', 'POST');
  }
  createJob(input: CreateJobInput) {
    return json<{ id: string }>('/api/jobs', 'POST', input);
  }
  rejectFiles(jobId: string, files: string[]) {
    return json<{ rejected: string[] }>(`/api/jobs/${pathPart(jobId)}/review/reject`, 'POST', { files });
  }
  restoreFiles(jobId: string, files: string[]) {
    return json<{ restored: string[] }>(`/api/jobs/${pathPart(jobId)}/review/restore`, 'POST', { files });
  }
  cropReviewItem(jobId: string, file: string, box: { x: number; y: number; w: number; h: number }) {
    return json<CropSaveResult>(
      `/api/jobs/${pathPart(jobId)}/review/${pathPart(file)}/crop`,
      'POST',
      box,
    );
  }
  async restoreReviewCrop(jobId: string, file: string) {
    await request(`/api/jobs/${pathPart(jobId)}/review/${pathPart(file)}/crop`, { method: 'DELETE' });
  }
  async setReviewPreset(jobId: string, preset: string) {
    await json(`/api/jobs/${pathPart(jobId)}/preset`, 'POST', { preset });
  }
  async markCropDone(jobId: string) {
    await json(`/api/jobs/${pathPart(jobId)}/crop-done`, 'POST', {});
  }
  async submitReview(jobId: string, action: 'approve' | 'refetch') {
    await json(`/api/jobs/${pathPart(jobId)}/review`, 'POST', { action });
  }
  async parkJob(jobId: string) {
    await json(`/api/jobs/${pathPart(jobId)}/park`, 'POST', {});
  }
  async cancelJob(jobId: string) {
    await json(`/api/jobs/${pathPart(jobId)}/cancel`, 'POST', {});
  }
  async extractEvenFrames(jobId: string, file: string, count: number) {
    const body = await json<{ frames: string[] }>(
      `/api/jobs/${pathPart(jobId)}/review/${pathPart(file)}/frames/even`,
      'POST',
      { count },
    );
    return body.frames;
  }
  getRawListing(name: string) {
    return request<RawListing>(`/api/raw/${pathPart(name)}`);
  }
  rejectRawFiles(name: string, files: string[]) {
    return json<{ ok: boolean; name: string; rejected: string[]; changed: string[]; rejected_count: number; images: number }>(
      `/api/raw/${pathPart(name)}/reject`, 'POST', { files });
  }
  restoreRawFiles(name: string, files: string[]) {
    return json<{ ok: boolean; name: string; rejected: string[]; restored: string[]; changed: string[]; rejected_count: number; images: number }>(
      `/api/raw/${pathPart(name)}/restore`, 'POST', { files });
  }
  duplicateDatasetItem(name: string, file: string) {
    return json<DatasetDuplicateResult>(
      `/api/datasets/${pathPart(name)}/items/${pathPart(file)}/duplicate`,
      'POST',
      {},
    );
  }
  async importRawImages(name: string, files: File[], origin: 'picker' | 'drop' | 'paste') {
    const form = new FormData();
    files.forEach((file) => form.append('files', file, file.name));
    form.append('origin', origin);
    return request<RawImportResult>(`/api/raw/${pathPart(name)}/import`, {
      method: 'POST', body: form,
    });
  }
  cropRawItem(name: string, file: string, box: { x: number; y: number; w: number; h: number }) {
    return json<CropSaveResult>(
      `/api/raw/${pathPart(name)}/${pathPart(file)}/crop`, 'POST', box,
    );
  }
  async restoreRawCrop(name: string, file: string) {
    await request(`/api/raw/${pathPart(name)}/${pathPart(file)}/crop`, { method: 'DELETE' });
  }
  async updateCaption(name: string, file: string, caption: string) {
    await json(`/api/datasets/${pathPart(name)}/items/${pathPart(file)}`, 'PATCH', { caption });
  }
  async recaptionItem(name: string, file: string) {
    return json<{ caption: string }>(
      `/api/datasets/${pathPart(name)}/items/${pathPart(file)}/recaption`,
      'POST',
      {},
    );
  }
  async deleteItem(name: string, file: string) {
    await request(`/api/datasets/${pathPart(name)}/items/${pathPart(file)}`, { method: 'DELETE' });
  }
  async uploadItems(name: string, files: File[]) {
    const form = new FormData();
    files.forEach((file) => form.append('files', file));
    await request(`/api/datasets/${pathPart(name)}/items`, { method: 'POST', body: form });
  }
  startCaption(name: string, mode: string, force: boolean) {
    return json<StageStartResponse>(
      `/api/datasets/${pathPart(name)}/stages/caption`, 'POST', { mode, force },
    );
  }
  startFetch(name: string, count: number) {
    return json<StageStartResponse>(
      `/api/datasets/${pathPart(name)}/stages/fetch`, 'POST', { count },
    );
  }
  getUpscaleStatus(name: string) {
    return request<UpscaleStatus>(
      `/api/datasets/${pathPart(name)}/stages/upscale`,
    );
  }
  startUpscale(name: string, input: { preset?: string; base_url?: string; workflow?: string; force?: boolean }) {
    return json<StageStartResponse>(
      `/api/datasets/${pathPart(name)}/stages/upscale`, 'POST', input,
    );
  }
  getComfyStatus(url: string) {
    return request<ComfyStatus>(
      `/api/comfyui/status?url=${encodeURIComponent(url)}`,
    );
  }
  getComfyConfig() {
    return request<ComfyUIConfig>('/api/comfyui');
  }
  saveComfyConfig(input: Partial<ComfyUIConfig> & { proxy_token?: string | null }) {
    return json<ComfyUIConfig>('/api/comfyui', 'PUT', input);
  }
  createComfyInstance(input: ComfyInstanceInput & { url: string }) {
    return json<ComfyUIConfig>('/api/comfyui/instances', 'POST', input);
  }
  updateComfyInstance(instanceId: string, input: ComfyInstanceInput) {
    return json<ComfyUIConfig>(`/api/comfyui/instances/${pathPart(instanceId)}`, 'PATCH', input);
  }
  deleteComfyInstance(instanceId: string) {
    return request<ComfyUIConfig>(`/api/comfyui/instances/${pathPart(instanceId)}`, { method: 'DELETE' });
  }
  selectComfyInstance(instanceId: string) {
    return json<ComfyUIConfig>(`/api/comfyui/instances/${pathPart(instanceId)}/select`, 'POST', {});
  }
  testComfyInstance(instanceId: string, timeout = 300) {
    return json<ComfyStatus>(
      `/api/comfyui/instances/${pathPart(instanceId)}/test?timeout=${encodeURIComponent(timeout)}`,
      'POST', {},
    );
  }
  testComfyConfig(input: { url?: string; proxy_token?: string | null }) {
    return json<ComfyStatus>('/api/comfyui/test', 'POST', input);
  }
  getCropStatus(name: string) {
    return request<CropStatus>(`/api/datasets/${pathPart(name)}/crop`);
  }
  cropUpscaledItem(name: string, file: string,
                   box: { x: number; y: number; w: number; h: number }) {
    return json<CropSaveResult>(
      `/api/datasets/${pathPart(name)}/${pathPart(file)}/crop`, 'POST', box,
    );
  }
  async restoreUpscaledCrop(name: string, file: string) {
    await request(`/api/datasets/${pathPart(name)}/${pathPart(file)}/crop`, {
      method: 'DELETE',
    });
  }
  async skipUpscaledCrop(name: string, file: string) {
    await json(`/api/datasets/${pathPart(name)}/${pathPart(file)}/crop-skip`, 'POST', {});
  }
  finishCrop(name: string) {
    return json<{ ok: boolean; done: boolean; files: number }>(
      `/api/datasets/${pathPart(name)}/crop-done`, 'POST', {},
    );
  }
  normalizeDataset(name: string, preset: string) {
    return json<NormalizeResponse>(
      `/api/datasets/${pathPart(name)}/stages/normalize`, 'POST', { preset },
    );
  }
  createPack(name: string, preset: string) {
    return json<PackResponse>(
      `/api/datasets/${pathPart(name)}/stages/pack`, 'POST', { preset },
    );
  }
  async rebuildDataset(name: string) {
    await json(`/api/datasets/${pathPart(name)}/rebuild`, 'POST', {});
  }
  syncPending(name: string) {
    return json<DatasetSyncResult>(`/api/datasets/${pathPart(name)}/sync-pending`, 'POST', {});
  }
  recoverDataset(name: string, trigger: string) {
    return json<StageStartResponse>(
      `/api/datasets/${pathPart(name)}/recover`, 'POST', { trigger },
    );
  }
  async deleteDataset(name: string, raw: boolean) {
    await request(`/api/datasets/${pathPart(name)}?raw=${raw ? 1 : 0}`, { method: 'DELETE' });
  }
  bulkDeleteDatasets(names: string[], raw: boolean, cancelReview = false) {
    return json<BulkDeleteDatasetsResult>('/api/datasets/bulk-delete', 'POST', {
      names, raw, cancel_review: cancelReview,
    });
  }
  mergeDatasets(input: {
    names: string[]; name: string; trigger: string;
    overwrite?: boolean; delete_sources?: boolean;
  }) {
    return json<MergeDatasetsResult>('/api/datasets/merge', 'POST', input);
  }
  async discardRaw(name: string, cancelReview = false) {
    const query = cancelReview ? '?cancel_review=1' : '';
    await request(`/api/raw/${pathPart(name)}${query}`, { method: 'DELETE' });
  }
  exportUrl(name: string, trigger: string) {
    const query = trigger.trim() ? `?trigger=${encodeURIComponent(trigger.trim())}` : '';
    return `/api/datasets/${pathPart(name)}/export${query}`;
  }
  async importDataset(files: File[], name: string, trigger: string, series = '') {
    const form = new FormData();
    files.forEach((file) => form.append('files', file, (file as File & { webkitRelativePath?: string }).webkitRelativePath || file.name));
    form.append('name', name);
    form.append('trigger', trigger);
    form.append('series', series);
    return request<ImportResult>('/api/datasets/import/upload', {
      method: 'POST',
      body: form,
    });
  }
  getFizgig() {
    return request<FizgigState>('/api/fizgig');
  }
  saveFizgig(input: FizgigConnectionInput) {
    return json<FizgigState>('/api/fizgig', 'PUT', input);
  }
  getFizgigInstances() {
    return request<FizgigInstances>('/api/fizgig/instances');
  }
  createFizgigInstance(input: FizgigInstanceInput) {
    return json<FizgigInstances>('/api/fizgig/instances', 'POST', input);
  }
  updateFizgigInstance(instanceId: string, input: FizgigInstanceInput) {
    return json<FizgigInstances>(`/api/fizgig/instances/${pathPart(instanceId)}`, 'PATCH', input);
  }
  deleteFizgigInstance(instanceId: string) {
    return request<FizgigInstances>(`/api/fizgig/instances/${pathPart(instanceId)}`, { method: 'DELETE' });
  }
  selectFizgigInstance(instanceId: string) {
    return json<FizgigInstances>(`/api/fizgig/instances/${pathPart(instanceId)}/select`, 'POST', {});
  }
  testFizgigInstance(instanceId: string, timeout = 30) {
    return json<{ reachable: boolean; url: string; detail: string }>(
      `/api/fizgig/instances/${pathPart(instanceId)}/test?timeout=${encodeURIComponent(timeout)}`,
      'POST', {},
    );
  }
  getFizgigProcess() {
    return request<FizgigProcessStatus>('/api/fizgig/process');
  }
  saveFizgigProcess(input: Partial<FizgigProcessConfig>) {
    return json<FizgigProcessStatus>('/api/fizgig/process', 'PUT', input);
  }
  startFizgigProcess() {
    return json<FizgigProcessStatus>('/api/fizgig/process/start', 'POST', {});
  }
  stopFizgigProcess() {
    return json<FizgigProcessStatus>('/api/fizgig/process/stop', 'POST', {});
  }
  uploadFizgigDataset(name: string) {
    return json<{ ok: boolean; name: string; folder?: string; dataset?: unknown }>(
      '/api/fizgig/upload', 'POST', { name },
    );
  }
  startFizgigTraining(input: FizgigTrainInput) {
    return json<FizgigTrainResult>('/api/fizgig/train', 'POST', input);
  }
  getFizgigRun(since = 0) {
    return request<{ run: FizgigState['run']; logs: Array<{ line: number; text: string }>; next: number }>(
      `/api/fizgig/run?since=${since}`,
    );
  }
  async stopFizgigTraining() {
    await json('/api/fizgig/stop', 'POST', {});
  }
  getFizgigOutputs() {
    return request<{ runs: FizgigOutputRun[]; folders: string[] }>('/api/fizgig/outputs');
  }
  fizgigDownloadUrl(path: string) {
    return `/api/fizgig/download?path=${encodeURIComponent(path)}`;
  }
  getModalRuntime() {
    return request<ModalRuntimeStatus>('/api/modal');
  }
  saveModalRuntime(input: ModalRuntimeInput) {
    return json<ModalRuntimeStatus>('/api/modal', 'PUT', input);
  }
  startModalRuntime() {
    return json<ModalRuntimeStatus>('/api/modal/start', 'POST', {});
  }
  stopModalRuntime() {
    return json<ModalRuntimeStatus>('/api/modal/stop', 'POST', {});
  }
  getModalInstances() {
    return request<ModalInstances>('/api/modal/instances');
  }
  createModalInstance(input: ModalInstanceInput) {
    return json<ModalInstances>('/api/modal/instances', 'POST', input);
  }
  updateModalInstance(instanceId: string, input: ModalInstanceInput) {
    return json<ModalInstances>(`/api/modal/instances/${pathPart(instanceId)}`, 'PATCH', input);
  }
  deleteModalInstance(instanceId: string) {
    return request<ModalInstances>(`/api/modal/instances/${pathPart(instanceId)}`, { method: 'DELETE' });
  }
  selectModalInstance(instanceId: string) {
    return json<ModalInstances>(`/api/modal/instances/${pathPart(instanceId)}/select`, 'POST', {});
  }
  checkModalInstance(instanceId: string) {
    return json<ModalInstanceCheck>(`/api/modal/instances/${pathPart(instanceId)}/check`, 'POST', {});
  }
  getCaptionBackend() {
    return request<CaptionBackendState>('/api/caption');
  }
  saveCaptionBackend(input: CaptionBackendInput) {
    return json<CaptionBackendState>('/api/caption', 'PUT', input);
  }
  testCaptionBackend() {
    return json<CaptionTestResult>('/api/caption/test', 'POST', {});
  }
  startCaptionBackend() {
    return json<CaptionBackendState>('/api/caption/start', 'POST', {});
  }
  stopCaptionBackend() {
    return json<CaptionStatus>('/api/caption/stop', 'POST', {});
  }
  getCaptionInstances() {
    return request<CaptionInstances>('/api/caption/instances');
  }
  discoverCaptionModels(input: CaptionModelsInput) {
    return json<CaptionModelCatalog>('/api/caption/models', 'POST', input);
  }
  createCaptionInstance(input: CaptionInstanceInput) {
    return json<CaptionInstances>('/api/caption/instances', 'POST', input);
  }
  updateCaptionInstance(instanceId: string, input: CaptionInstanceInput) {
    return json<CaptionInstances>(`/api/caption/instances/${pathPart(instanceId)}`, 'PATCH', input);
  }
  deleteCaptionInstance(instanceId: string) {
    return request<CaptionInstances>(`/api/caption/instances/${pathPart(instanceId)}`, { method: 'DELETE' });
  }
  selectCaptionInstance(instanceId: string) {
    return json<CaptionInstances>(`/api/caption/instances/${pathPart(instanceId)}/select`, 'POST', {});
  }
  testCaptionInstance(instanceId: string) {
    return json<CaptionTestResult>(`/api/caption/instances/${pathPart(instanceId)}/test`, 'POST', {});
  }
  getTrainingQueue() {
    return request<TrainingQueueSummary>('/api/train/queue');
  }
  enqueueTraining(input: TrainingEnqueueInput) {
    return json<TrainingQueueSummary>('/api/train/queue', 'POST', input);
  }
  generateSamplePrompts(input: SamplePromptsInput) {
    return json<SamplePromptResult>('/api/train/sample-prompts', 'POST', input);
  }
  approveTraining(jobId: string, input: TrainingApproveInput = {}) {
    return json<TrainingQueueSummary>(
      `/api/train/queue/${pathPart(jobId)}/approve`, 'POST', input,
    );
  }
  continueTraining(jobId: string, input: TrainingContinueInput) {
    return json<TrainingQueueSummary>(
      `/api/train/queue/${pathPart(jobId)}/continue`, 'POST', input,
    );
  }
  stopTraining(jobId: string) {
    return json<TrainingQueueSummary>(`/api/train/queue/${pathPart(jobId)}/stop`, 'POST', {});
  }
  retryTraining(jobId: string) {
    return json<TrainingQueueSummary>(`/api/train/queue/${pathPart(jobId)}/retry`, 'POST', {});
  }
  removeTraining(jobId: string) {
    return request<TrainingQueueSummary>(`/api/train/queue/${pathPart(jobId)}`, { method: 'DELETE' });
  }
  getTrainingSamples(jobId: string) {
    return request<{ job_id: string; items: TrainingSample[]; error?: string }>(
      `/api/train/queue/${pathPart(jobId)}/samples`,
    );
  }
  trainingSampleUrl(jobId: string, path: string) {
    return `/api/train/queue/${pathPart(jobId)}/sample?path=${encodeURIComponent(path)}`;
  }
  async hfDownloadCommand(
    repo: string,
    path: string,
    tool: 'curl' | 'wget' | 'aria2c' = 'curl',
  ): Promise<{ command: string; url: string; file: string; tool?: string }> {
    const params = 'repo=' + encodeURIComponent(repo)
      + '&path=' + encodeURIComponent(path)
      + '&tool=' + encodeURIComponent(tool);
    return request('/api/hf/download-command?' + params);
  }
  listWorkflows() {
    return request<Workflow[]>('/api/workflows');
  }
  getWorkflow(workflowId: string) {
    return request<Workflow>(`/api/workflows/${pathPart(workflowId)}`);
  }
  startWorkflow(input: WorkflowStartInput) {
    return json<Workflow>('/api/workflows', 'POST', input);
  }
  resumeWorkflow(workflowId: string, confirmSpend = false) {
    return json<Workflow>(
      `/api/workflows/${pathPart(workflowId)}/resume`, 'POST', { confirm_spend: confirmSpend },
    );
  }
  approveWorkflowTest(workflowId: string, input: { epochs?: number; megapixels?: string } = {}) {
    return json<Workflow>(`/api/workflows/${pathPart(workflowId)}/approve-test`, 'POST', input);
  }
  cancelWorkflow(workflowId: string) {
    return json<Workflow>(`/api/workflows/${pathPart(workflowId)}/cancel`, 'POST', {});
  }
  retryWorkflow(workflowId: string) {
    return json<Workflow>(`/api/workflows/${pathPart(workflowId)}/retry`, 'POST', {});
  }
  releaseWorkflowGate(workflowId: string, nodeId: string, decision: 'approve' | 'reject' = 'approve') {
    return json<Workflow>(
      `/api/workflows/${pathPart(workflowId)}/nodes/${pathPart(nodeId)}/gate`,
      'POST', { decision },
    );
  }
  retryWorkflowNode(workflowId: string, nodeId: string) {
    return json<Workflow>(
      `/api/workflows/${pathPart(workflowId)}/nodes/${pathPart(nodeId)}/retry`,
      'POST', {},
    );
  }
  getAgentStatus() {
    return request<AgentStatus>('/api/agent/status');
  }
  listAgentMcp() {
    return request<AgentMcpCatalog>('/api/agent/mcp');
  }
  listAgentModels() {
    return request<AgentModelCatalog>('/api/agent/models');
  }
  getAgentAuth() {
    return request<AgentAuthConfig>('/api/agent/auth');
  }
  saveAgentAuth(input: AgentAuthInput) {
    return json<AgentAuthConfig>('/api/agent/auth', 'PUT', input);
  }
  clearAgentAuth(providerId: string) {
    return request<AgentAuthConfig>(`/api/agent/auth/${pathPart(providerId)}`, { method: 'DELETE' });
  }
  saveAgentModel(selection: ModelSelection) {
    return json<AgentModelCatalog>('/api/agent/model', 'PUT', selection);
  }
  clearAgentModel() {
    return json<AgentModelCatalog>('/api/agent/model', 'DELETE');
  }
  listAgentSessions(limit = 20) {
    return request<AgentSessionSummary[]>(`/api/agent/sessions?limit=${limit}`);
  }
  createAgentSession(context: AgentContext, title = '') {
    return json<AgentSession>('/api/agent/sessions', 'POST', { context, title });
  }
  getAgentSession(sessionId: string) {
    return request<AgentSession>(`/api/agent/sessions/${pathPart(sessionId)}`);
  }
  renameAgentSession(sessionId: string, title: string) {
    return json<AgentSession>(`/api/agent/sessions/${pathPart(sessionId)}`, 'PATCH', { title });
  }
  async deleteAgentSession(sessionId: string) {
    await request(`/api/agent/sessions/${pathPart(sessionId)}`, { method: 'DELETE' });
  }
  sendAgentMessage(sessionId: string, text: string, context: AgentContext) {
    return json<AgentSession>(`/api/agent/sessions/${pathPart(sessionId)}/messages`, 'POST', { text, context });
  }
  getModelSettings(providerId = '', refresh = false) {
    const params = new URLSearchParams();
    if (providerId) params.set('provider_id', providerId);
    if (refresh) params.set('refresh', 'true');
    const query = params.toString();
    return request<ModelProviderSettings>(`/api/model-settings${query ? `?${query}` : ''}`);
  }
  saveModelSettings(selection: ModelSelection) {
    return json<ModelProviderSettings>('/api/model-settings', 'PUT', selection);
  }
  listModelProviders() {
    return request<ModelProvider[]>('/api/model-providers');
  }
  createModelProvider(input: ModelProviderInput) {
    return json<ModelProvider>('/api/model-providers', 'POST', input);
  }
  updateModelProvider(providerId: string, input: ModelProviderInput) {
    return json<ModelProvider>(`/api/model-providers/${pathPart(providerId)}`, 'PUT', input);
  }
  async deleteModelProvider(providerId: string) {
    await request(`/api/model-providers/${pathPart(providerId)}`, { method: 'DELETE' });
  }
  testModelProvider(providerId: string) {
    return json<{ ok: boolean; [key: string]: unknown }>(
      `/api/model-providers/${pathPart(providerId)}/test`, 'POST', {},
    );
  }
  cancelAgentTurn(sessionId: string) {
    return json<AgentSession>(`/api/agent/sessions/${pathPart(sessionId)}/cancel`, 'POST', {});
  }
  openAgentStream(sessionId: string, handlers: AgentStreamHandlers): JobStream {
    let socket: WebSocket | null = null;
    let closed = false;
    let tries = 0;
    let timer: number | undefined;
    const connect = () => {
      if (closed) return;
      const protocol = location.protocol === 'https:' ? 'wss' : 'ws';
      socket = new WebSocket(`${protocol}://${location.host}/ws/agent/${pathPart(sessionId)}`);
      socket.onopen = () => {
        tries = 0;
        handlers.onState?.('open');
      };
      socket.onmessage = (message) => {
        try {
          handlers.onEvent(JSON.parse(message.data) as AgentStreamEvent);
        } catch {
          handlers.onEvent({ type: 'error', message: '无法读取 Agent 事件' });
        }
      };
      socket.onclose = () => {
        if (closed) return;
        tries += 1;
        handlers.onState?.('reconnecting');
        if (tries <= 20) timer = window.setTimeout(connect, Math.min(5000, 350 * tries));
        else handlers.onState?.('closed');
      };
    };
    connect();
    return {
      close() {
        closed = true;
        if (timer) window.clearTimeout(timer);
        socket?.close();
        handlers.onState?.('closed');
      },
    };
  }
  openJobStream(jobId: string, handlers: JobStreamHandlers): JobStream {
    let socket: WebSocket | null = null;
    let closed = false;
    let tries = 0;
    let timer: number | undefined;

    const connect = () => {
      if (closed) return;
      const protocol = location.protocol === 'https:' ? 'wss' : 'ws';
      socket = new WebSocket(`${protocol}://${location.host}/ws/jobs/${pathPart(jobId)}`);
      socket.onopen = () => {
        tries = 0;
        handlers.onState?.('open');
      };
      socket.onmessage = (message) => {
        try {
          handlers.onEvent(JSON.parse(message.data) as JobEvent);
        } catch {
          handlers.onEvent({ type: 'error', message: '无法读取任务事件' });
        }
      };
      socket.onclose = () => {
        if (closed) return;
        handlers.onState?.('reconnecting');
        tries += 1;
        if (tries <= 40) timer = window.setTimeout(connect, Math.min(8000, 400 * tries));
        else handlers.onState?.('closed');
      };
    };

    connect();
    return {
      close() {
        closed = true;
        if (timer) window.clearTimeout(timer);
        socket?.close();
        handlers.onState?.('closed');
      },
    };
  }
}

export const apiDataSource = new ApiStudioDataSource();
