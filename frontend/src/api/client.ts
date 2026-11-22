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
import type {
  AgentStreamHandlers,
  CreateJobInput,
  JobStream,
  JobStreamHandlers,
  StudioDataSource,
} from './source';

async function request<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await fetch(url, init);
  const contentType = response.headers.get('content-type') || '';
  const body = contentType.includes('application/json')
    ? await response.json()
    : await response.text();
  if (!response.ok) {
    const message = typeof body === 'object' && body && 'error' in body
      ? String(body.error)
      : `请求失败（${response.status}）`;
    throw new Error(message);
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
  getServerStatus() {
    return request<{ running: boolean }>('/api/server');
  }
  getVersion() {
    return request<{ version: string }>('/api/version');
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
  recoverDataset(name: string, trigger: string) {
    return json<StageStartResponse>(
      `/api/datasets/${pathPart(name)}/recover`, 'POST', { trigger },
    );
  }
  async deleteDataset(name: string, raw: boolean) {
    await request(`/api/datasets/${pathPart(name)}?raw=${raw ? 1 : 0}`, { method: 'DELETE' });
  }
  async discardRaw(name: string) {
    await request(`/api/raw/${pathPart(name)}`, { method: 'DELETE' });
  }
  exportUrl(name: string, trigger: string) {
    const query = trigger.trim() ? `?trigger=${encodeURIComponent(trigger.trim())}` : '';
    return `/api/datasets/${pathPart(name)}/export${query}`;
  }
  async importDataset(files: File[], name: string, trigger: string) {
    const form = new FormData();
    files.forEach((file) => form.append('files', file, (file as File & { webkitRelativePath?: string }).webkitRelativePath || file.name));
    form.append('name', name);
    form.append('trigger', trigger);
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
  getTrainingQueue() {
    return request<TrainingQueueSummary>('/api/train/queue');
  }
  enqueueTraining(input: TrainingEnqueueInput) {
    return json<TrainingQueueSummary>('/api/train/queue', 'POST', input);
  }
  approveTraining(jobId: string, input: TrainingApproveInput = {}) {
    return json<TrainingQueueSummary>(
      `/api/train/queue/${pathPart(jobId)}/approve`, 'POST', input,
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
    return request<{ job_id: string; items: TrainingSample[] }>(
      `/api/train/queue/${pathPart(jobId)}/samples`,
    );
  }
  trainingSampleUrl(jobId: string, path: string) {
    return `/api/train/queue/${pathPart(jobId)}/sample?path=${encodeURIComponent(path)}`;
  }
  getAgentStatus() {
    return request<AgentStatus>('/api/agent/status');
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
  sendAgentMessage(sessionId: string, text: string, context: AgentContext) {
    return json<AgentSession>(`/api/agent/sessions/${pathPart(sessionId)}/messages`, 'POST', { text, context });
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
