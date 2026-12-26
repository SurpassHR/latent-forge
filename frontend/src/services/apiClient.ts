import type {
  AgentConfig,
  AgentMessage,
  AgentSession,
  AnnotationCreateInput,
  AnnotationDatasetDetail,
  AnnotationDatasetSummary,
  AnnotationGeometry,
  AnnotationPatchInput,
  AnnotationRecord,
  AppSettings,
  AssetI2iInstruction,
  CaptionMode,
  ColabAcceleratorOption,
  CollectionItem,
  CropBox,
  DatasetScheme,
  DatasetType,
  HfBackupConfig,
  I2IPairRef,
  ImportExecutePayload,
  ImportScanResult,
  MediaAsset,
  ModalGpuOption,
  PairingProjectSummary,
  PairingSide,
  PairingState,
  PrivacyDetectionJob,
  PrivacyDetectionJobSummary,
  PrivacyDetectionManagedModel,
  PrivacyDetectionModelDeleteResult,
  PrivacyDetectionModelDownloadResult,
  PrivacyDetectionModelKind,
  PrivacyDetectionModelStatus,
  PrivacyDetectionSaveResult,
  PromptSettings,
  PromptTemplate,
  PromptTemplateInput,
  ServerInstance,
  ServerKind,
  SidebarNavItemId,
  TrainingEnqueueInput,
  TrainingFamilyOption,
  TrainingJob,
  TrainingTemplate,
  TrainingTemplateInput,
  RemoteTrainingSnapshot,
  UpscaleJobState,
  WorkspaceItem,
  WorkspaceSummary,
} from '../types/flow';

export interface WorkspaceSnapshot {
  projectTitle: string;
  projectCoverId: string | null;
  sidebarOrder: SidebarNavItemId[];
  appSettings: AppSettings;
  promptSettings: PromptSettings;
  agentConfig: AgentConfig;
  workspaces: WorkspaceItem[];
  /** Workspace the backend scoped this snapshot to; null = none selected. */
  activeWorkspaceId?: string | null;
  assets: MediaAsset[];
  collections: CollectionItem[];
  i2iPairs?: I2IPairRef[];
  servers: ServerInstance[];
  trainingJobs: TrainingJob[];
  agentSessions: AgentSession[];
  upscaleJob?: UpscaleJobState | null;
}

export interface WorkspaceEvent {
  type: string;
  payload: Record<string, unknown>;
  ts?: number;
}

export class ApiError extends Error {
  status: number;

  constructor(message: string, status: number) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
  }
}

// The workspace the frontend is currently scoped to. The backend reads the
// X-Workspace-Id header (or ?workspaceId= for the SSE stream) to resolve the
// data domain. null means "use the backend's primary workspace".
let activeWorkspaceId: string | null = null;

export function getActiveWorkspaceId(): string | null {
  return activeWorkspaceId;
}

export function setActiveWorkspaceId(id: string | null): void {
  activeWorkspaceId = id && id.trim() ? id : null;
}

// Render an API error ``detail`` as a readable string. FastAPI returns either a
// plain string or an array of validation-error objects ({loc,msg,...}); the
// latter collapses to "[object Object]" under String(), so flatten it.
function formatDetail(detail: unknown): string | null {
  if (detail == null) return null;
  if (typeof detail === 'string') return detail;
  if (Array.isArray(detail)) {
    const parts = detail.map((item) => {
      if (item && typeof item === 'object') {
        const loc = Array.isArray((item as { loc?: unknown }).loc)
          ? (item as { loc: unknown[] }).loc.filter((s) => s !== 'body').join('.')
          : '';
        const msg = (item as { msg?: unknown }).msg;
        const text = typeof msg === 'string' ? msg : JSON.stringify(item);
        return loc ? `${loc}: ${text}` : text;
      }
      return String(item);
    });
    return parts.length ? parts.join('；') : null;
  }
  if (typeof detail === 'object') {
    try {
      return JSON.stringify(detail);
    } catch {
      return String(detail);
    }
  }
  return String(detail);
}

async function req<T>(path: string, init?: RequestInit): Promise<T> {
  const headers = new Headers(init?.headers || {});
  if (!(init?.body instanceof FormData) && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json');
  }
  // Every request is scoped to the active workspace so the backend resolves
  // the right data domain. The id is kept in a module-level variable that the
  // store updates when the user switches workspaces.
  const wsId = getActiveWorkspaceId();
  if (wsId) headers.set('X-Workspace-Id', wsId);
  const resp = await fetch(path, { ...init, headers });
  if (!resp.ok) {
    let msg = `HTTP ${resp.status}`;
    try {
      const data = await resp.json();
      // FastAPI validation errors put an array of {loc,msg,...} objects in
      // ``detail``; collapsing them with String() yields "[object Object]".
      // Flatten those into readable "field: message" lines instead.
      msg = formatDetail(data?.detail) ?? formatDetail(data?.error) ?? msg;
    } catch {
      // ignore non-json error
    }
    throw new ApiError(msg, resp.status);
  }
  if (resp.status === 204) return undefined as T;
  return resp.json() as Promise<T>;
}

export const apiClient = {
  getWorkspace: () => req<WorkspaceSnapshot>('/api/workspace'),
  patchWorkspacePrefs: (
    patch: Partial<{
      projectTitle: string;
      projectCoverId: string | null;
      sidebarOrder: SidebarNavItemId[];
      appSettings: AppSettings;
      promptSettings: PromptSettings;
      agentConfig: AgentConfig;
      workspaces: WorkspaceItem[];
    }>
  ) =>
    req<{ ok: boolean }>('/api/workspace/prefs', {
      method: 'PATCH',
      body: JSON.stringify(patch),
    }),
  resetWorkspace: () =>
    req<WorkspaceSnapshot>('/api/workspace/reset', { method: 'POST' }),

  // ---- Multi-workspace registry (data isolation) ------------------------
  listWorkspaces: () =>
    req<{ workspaces: WorkspaceItem[]; activeWorkspaceId: string | null }>('/api/workspaces'),
  listWorkspaceSummaries: () =>
    req<{ summaries: WorkspaceSummary[] }>('/api/workspaces/summaries'),
  createWorkspace: (name: string) =>
    req<{ workspace: WorkspaceItem }>('/api/workspaces', {
      method: 'POST',
      body: JSON.stringify({ name }),
    }),
  patchWorkspace: (workspaceId: string, patch: { name?: string; pinned?: boolean }) =>
    req<{ workspace: WorkspaceItem }>(`/api/workspaces/${encodeURIComponent(workspaceId)}`, {
      method: 'PATCH',
      body: JSON.stringify(patch),
    }),
  deleteWorkspace: (workspaceId: string) =>
    req<{ ok: boolean; deleted: string }>(`/api/workspaces/${encodeURIComponent(workspaceId)}`, {
      method: 'DELETE',
    }),

  // Workspace scope helpers (used by the store when switching workspaces).
  getActiveWorkspaceId,
  setActiveWorkspaceId,

  uploadAssets: (
    files: FileList | File[],
    collectionId: string | null,
    options?: { maskData?: unknown[]; maskBase?: Blob | File | null }
  ) => {
    const fd = new FormData();
    Array.from(files).forEach((f) => fd.append('files', f));
    if (collectionId) fd.append('collectionId', collectionId);
    if (options?.maskData !== undefined) {
      fd.append('maskData', JSON.stringify(options.maskData));
    }
    if (options?.maskBase) {
      const baseFile =
        options.maskBase instanceof File
          ? options.maskBase
          : new File([options.maskBase], 'mask-base.png', {
              type: options.maskBase.type || 'image/png',
            });
      fd.append('maskBase', baseFile, baseFile.name);
    }
    return req<{ assets: MediaAsset[] }>('/api/assets/upload', {
      method: 'POST',
      body: fd,
    });
  },
  updateAssetMask: (
    id: string,
    image: File,
    maskData: unknown[],
    maskBase?: Blob | File | null
  ) => {
    const fd = new FormData();
    fd.append('image', image, image.name);
    fd.append('maskData', JSON.stringify(maskData));
    if (maskBase) {
      const baseFile =
        maskBase instanceof File
          ? maskBase
          : new File([maskBase], 'mask-base.png', {
              type: maskBase.type || 'image/png',
            });
      fd.append('maskBase', baseFile, baseFile.name);
    }
    return req<MediaAsset>(`/api/assets/${encodeURIComponent(id)}/mask`, {
      method: 'POST',
      body: fd,
    });
  },
  fetchAssetBlob: async (
    assetId: string,
    variant: 'current' | 'orig' | 'mask-base' = 'current'
  ): Promise<{ blob: Blob; contentType: string }> => {
    const route =
      variant === 'orig'
        ? `/media/${encodeURIComponent(assetId)}/orig`
        : variant === 'mask-base'
          ? `/media/${encodeURIComponent(assetId)}/mask-base`
          : `/media/${encodeURIComponent(assetId)}`;
    const headers = new Headers({ Accept: 'image/*,*/*;q=0.8' });
    const wsId = getActiveWorkspaceId();
    if (wsId) headers.set('X-Workspace-Id', wsId);
    const resp = await fetch(route, { method: 'GET', headers });
    if (!resp.ok) {
      let msg = `HTTP ${resp.status}`;
      try {
        const data = await resp.json();
        msg = formatDetail(data?.detail) ?? formatDetail(data?.error) ?? msg;
      } catch {
        // ignore non-json error
      }
      throw new ApiError(msg, resp.status);
    }
    const blob = await resp.blob();
    return {
      blob,
      contentType:
        blob.type || resp.headers.get('content-type') || 'application/octet-stream',
    };
  },
  generateAssets: (body: {
    prompt: string;
    mode: 'image' | 'video';
    aspectRatio: string;
    model: string;
    resolution: string;
    thinkingLevel: 'low' | 'medium' | 'high';
    count: number;
    collectionId: string | null;
    ingredientIds: string[];
  }) =>
    req<{ assets: MediaAsset[] }>('/api/assets/generate', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  patchAsset: (
    id: string,
    patch: { title?: string; favorite?: boolean; collectionId?: string | null; caption?: string; description?: string }
  ) =>
    req<MediaAsset>(`/api/assets/${encodeURIComponent(id)}`, {
      method: 'PATCH',
      body: JSON.stringify(patch),
    }),
  getAssetI2iInstructions: (id: string) =>
    req<{ items: AssetI2iInstruction[] }>(
      `/api/assets/${encodeURIComponent(id)}/i2i-instructions`
    ),
  updateAssetI2iInstruction: (
    id: string,
    collectionId: string,
    instruction: string
  ) =>
    req<{ items: AssetI2iInstruction[] }>(
      `/api/assets/${encodeURIComponent(id)}/i2i-instructions`,
      {
        method: 'PATCH',
        body: JSON.stringify({ collectionId, instruction }),
      }
    ),
  duplicateAsset: (id: string) =>
    req<MediaAsset>(`/api/assets/${encodeURIComponent(id)}/duplicate`, { method: 'POST' }),
  moveAssets: (assetIds: string[], collectionId: string | null) =>
    req<{ assets: MediaAsset[] }>('/api/assets/move', {
      method: 'POST',
      body: JSON.stringify({ assetIds, collectionId }),
    }),
  copyAssets: (assetIds: string[], collectionId: string | null) =>
    req<{ assets: MediaAsset[]; skipped: number }>('/api/assets/copy', {
      method: 'POST',
      body: JSON.stringify({ assetIds, collectionId }),
    }),
  trashAssets: (assetIds: string[]) =>
    req<{ assets: MediaAsset[] }>('/api/assets/trash', {
      method: 'POST',
      body: JSON.stringify({ assetIds }),
    }),
  restoreAssets: (assetIds: string[]) =>
    req<{ assets: MediaAsset[]; restoredCollectionIds?: string[] }>('/api/assets/restore', {
      method: 'POST',
      body: JSON.stringify({ assetIds }),
    }),
  restoreAllTrash: () =>
    req<{ assets: MediaAsset[]; collections?: CollectionItem[] }>('/api/assets/restore-all', {
      method: 'POST',
    }),
  emptyTrash: () =>
    req<{ deletedIds: string[]; deletedCollectionIds?: string[] }>('/api/assets/trash', {
      method: 'DELETE',
    }),
  permanentDelete: (ids: { assetIds: string[]; collectionIds: string[] }) =>
    req<{ deletedIds: string[]; deletedCollectionIds: string[] }>(
      '/api/assets/permanent',
      {
        method: 'DELETE',
        body: JSON.stringify(ids),
      }
    ),
  cropAsset: (id: string, box: CropBox) =>
    req<MediaAsset>(`/api/assets/${encodeURIComponent(id)}/crop`, {
      method: 'POST',
      body: JSON.stringify(box),
    }),
  skipCropAsset: (id: string) =>
    req<MediaAsset>(`/api/assets/${encodeURIComponent(id)}/crop/skip`, { method: 'POST' }),
  restoreCropAsset: (id: string) =>
    req<MediaAsset>(`/api/assets/${encodeURIComponent(id)}/crop/restore`, { method: 'POST' }),

  createCollection: (
    name: string,
    parentId: string | null,
    datasetType: DatasetType = 'normal',
    sourceCollectionIds?: string[]
  ) =>
    req<CollectionItem>('/api/collections', {
      method: 'POST',
      body: JSON.stringify({
        name,
        parentId,
        datasetType,
        ...(sourceCollectionIds && sourceCollectionIds.length > 0 ? { sourceCollectionIds } : {}),
      }),
    }),
  createCollectionFromSelection: (assetIds: string[], name: string, parentId: string | null) =>
    req<{ collection: CollectionItem; assets: MediaAsset[] }>(
      '/api/collections/from-selection',
      {
        method: 'POST',
        body: JSON.stringify({ assetIds, name, parentId }),
      }
    ),
  patchCollection: (
    id: string,
    patch: Partial<{
      name: string;
      parentId: string | null;
      favorite: boolean;
      expanded: boolean;
      datasetType: DatasetType;
      triggerWord: string;
      scheme: DatasetScheme;
      captionMode: CaptionMode;
      sourceCollectionIds: string[];
    }>
  ) =>
    req<CollectionItem>(`/api/collections/${encodeURIComponent(id)}`, {
      method: 'PATCH',
      body: JSON.stringify(patch),
    }),
  deleteCollection: (id: string) =>
    req<{ trashedIds: string[]; trashedAssetIds?: string[]; trashedAt?: number }>(
      `/api/collections/${encodeURIComponent(id)}`,
      {
        method: 'DELETE',
      }
    ),
  restoreCollection: (id: string) =>
    req<{ restoredCollectionIds: string[]; restoredAssetIds: string[] }>(
      `/api/collections/${encodeURIComponent(id)}/restore`,
      {
        method: 'POST',
      }
    ),
  transferCollectionAssets: (
    sourceCollectionId: string,
    body: {
      targetCollectionId: string | null;
      mode: 'copy' | 'move';
      includeSubcollections?: boolean;
    }
  ) =>
    req<{ assets: MediaAsset[]; skipped: number; mode: 'copy' | 'move' }>(
      `/api/collections/${encodeURIComponent(sourceCollectionId)}/transfer`,
      {
        method: 'POST',
        body: JSON.stringify(body),
      }
    ),
  duplicateCollection: (
    id: string,
    opts?: {
      parentId?: string | null;
      name?: string;
      includeSubcollections?: boolean;
    }
  ) =>
    req<{
      collection: CollectionItem;
      collections: CollectionItem[];
      assets: MediaAsset[];
      pairs: I2IPairRef[];
    }>(`/api/collections/${encodeURIComponent(id)}/duplicate`, {
      method: 'POST',
      body: JSON.stringify({
        ...(opts && 'parentId' in opts ? { parentId: opts.parentId } : {}),
        ...(opts?.name ? { name: opts.name } : {}),
        ...(opts?.includeSubcollections !== undefined
          ? { includeSubcollections: opts.includeSubcollections }
          : {}),
      }),
    }),
  exportCollectionZip: (id: string, prependTrigger: boolean) =>
    req<{
      filename: string;
      downloadUrl: string;
      manifestPath: string;
      itemCount: number;
      layout?: 'flat' | 'start-end';
      sizeBytes: number;
    }>(`/api/collections/${encodeURIComponent(id)}/export`, {
      method: 'POST',
      body: JSON.stringify({ prependTrigger }),
    }),

  getAnnotationDatasets: () =>
    req<AnnotationDatasetSummary[]>('/api/annotation-datasets'),
  getAnnotationDataset: (collectionId: string) =>
    req<AnnotationDatasetDetail>(
      `/api/annotation-datasets/${encodeURIComponent(collectionId)}`
    ),
  listAnnotations: (collectionId: string, assetId?: string) => {
    const qs = assetId ? `?assetId=${encodeURIComponent(assetId)}` : '';
    return req<AnnotationRecord[]>(
      `/api/annotation-datasets/${encodeURIComponent(collectionId)}/annotations${qs}`
    );
  },
  createAnnotation: (collectionId: string, body: AnnotationCreateInput) =>
    req<AnnotationRecord>(
      `/api/annotation-datasets/${encodeURIComponent(collectionId)}/annotations`,
      {
        method: 'POST',
        body: JSON.stringify(body),
      }
    ),
  updateAnnotation: (
    collectionId: string,
    annotationId: string,
    patch: AnnotationPatchInput,
    expectedUpdatedAt?: number
  ) => {
    const qs =
      expectedUpdatedAt != null
        ? `?expectedUpdatedAt=${encodeURIComponent(String(expectedUpdatedAt))}`
        : '';
    return req<AnnotationRecord>(
      `/api/annotation-datasets/${encodeURIComponent(collectionId)}/annotations/${encodeURIComponent(
        annotationId
      )}${qs}`,
      {
        method: 'PATCH',
        body: JSON.stringify(patch),
      }
    );
  },
  deleteAnnotation: (collectionId: string, annotationId: string) =>
    req<{ deletedId: string; deleted: boolean }>(
      `/api/annotation-datasets/${encodeURIComponent(collectionId)}/annotations/${encodeURIComponent(
        annotationId
      )}`,
      { method: 'DELETE' }
    ),

  upscaleAssets: (assetIds: string[], scale: '2x' | '4x' = '2x', quiet = false) =>
    req<{ updated: MediaAsset[]; engine: string; message: string }>('/api/ops/upscale', {
      method: 'POST',
      body: JSON.stringify({ assetIds, scale, allowLocalFallback: true, quiet }),
    }),
  startUpscaleJob: (assetIds: string[], scale: '2x' | '4x' = '2x') =>
    req<UpscaleJobState>('/api/ops/upscale/jobs', {
      method: 'POST',
      body: JSON.stringify({ assetIds, scale, allowLocalFallback: false }),
    }),
  getUpscaleJob: () => req<{ job: UpscaleJobState | null }>('/api/ops/upscale/jobs/current'),
  cancelUpscaleJob: () =>
    req<{ job: UpscaleJobState | null }>('/api/ops/upscale/jobs/cancel', { method: 'POST' }),
  captionAssets: (assetIds: string[], modelName?: string, mode: CaptionMode = 'long') =>
    req<{ updated: MediaAsset[]; offline: boolean; serverUrl?: string; message: string }>(
      '/api/ops/caption',
      {
        method: 'POST',
        body: JSON.stringify({ assetIds, modelName, mode }),
      }
    ),
  autoCropAssets: (assetIds: string[]) =>
    req<{ updated: MediaAsset[]; presets: Record<string, string>; message: string }>(
      '/api/ops/auto-crop',
      {
        method: 'POST',
        body: JSON.stringify({ assetIds }),
      }
    ),

  testServer: (id: string) =>
    req<ServerInstance>(`/api/servers/${encodeURIComponent(id)}/test`, { method: 'POST' }),
  toggleServerPower: (id: string) =>
    req<ServerInstance>(`/api/servers/${encodeURIComponent(id)}/power`, { method: 'POST' }),
  releaseServer: (id: string) =>
    req<ServerInstance>(`/api/servers/${encodeURIComponent(id)}/release`, { method: 'POST' }),
  confirmColabDriveAuth: (id: string) =>
    req<ServerInstance>(`/api/servers/${encodeURIComponent(id)}/drive-auth-confirm`, {
      method: 'POST',
    }),
  refreshColabSessions: (id: string) =>
    req<ServerInstance>(`/api/servers/${encodeURIComponent(id)}/colab-sessions/refresh`, {
      method: 'POST',
    }),
  adoptColabSession: (id: string, endpoint: string) =>
    req<ServerInstance>(`/api/servers/${encodeURIComponent(id)}/colab-sessions/adopt`, {
      method: 'POST',
      body: JSON.stringify({ endpoint }),
    }),
  stopColabSession: (id: string, endpoint: string) =>
    req<ServerInstance>(`/api/servers/${encodeURIComponent(id)}/colab-sessions/stop`, {
      method: 'POST',
      body: JSON.stringify({ endpoint }),
    }),
  selectServer: (id: string) =>
    req<ServerInstance[]>(`/api/servers/${encodeURIComponent(id)}/select`, { method: 'POST' }),
  addServer: (input: {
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
  }) =>
    req<ServerInstance>('/api/servers', {
      method: 'POST',
      body: JSON.stringify(input),
    }),
  updateServer: (
    id: string,
    patch: Partial<ServerInstance> & {
      token?: string;
      clearToken?: boolean;
      password?: string;
      clearPassword?: boolean;
      config?: Record<string, unknown>;
    }
  ) =>
    req<ServerInstance>(`/api/servers/${encodeURIComponent(id)}`, {
      method: 'PATCH',
      body: JSON.stringify(patch),
    }),
  deleteServer: (id: string) =>
    req<ServerInstance[]>(`/api/servers/${encodeURIComponent(id)}`, {
      method: 'DELETE',
    }),
  getGpuCatalog: () => req<ModalGpuOption[]>('/api/servers/gpu-catalog'),
  getColabCatalog: () => req<ColabAcceleratorOption[]>('/api/servers/colab-catalog'),

  getTrainingSchema: (serverId?: string) =>
    req<{
      online: boolean;
      serverId: string;
      serverName: string;
      families: TrainingFamilyOption[];
    }>(
      serverId
        ? `/api/training/schema?server_id=${encodeURIComponent(serverId)}`
        : '/api/training/schema'
    ),

  listTrainingTemplates: () =>
    req<{ templates: TrainingTemplate[] }>('/api/training/templates'),
  createTrainingTemplate: (input: TrainingTemplateInput) =>
    req<TrainingTemplate>('/api/training/templates', {
      method: 'POST',
      body: JSON.stringify(input),
    }),
  updateTrainingTemplate: (id: string, patch: Partial<TrainingTemplateInput>) =>
    req<TrainingTemplate>(`/api/training/templates/${encodeURIComponent(id)}`, {
      method: 'PATCH',
      body: JSON.stringify(patch),
    }),
  deleteTrainingTemplate: (id: string) =>
    req<{ deleted: string }>(`/api/training/templates/${encodeURIComponent(id)}`, {
      method: 'DELETE',
    }),
  listPromptTemplates: () =>
    req<{ templates: PromptTemplate[] }>('/api/prompt-templates'),
  createPromptTemplate: (input: PromptTemplateInput) =>
    req<PromptTemplate>('/api/prompt-templates', {
      method: 'POST',
      body: JSON.stringify(input),
    }),
  updatePromptTemplate: (id: string, patch: Partial<PromptTemplateInput>) =>
    req<PromptTemplate>(`/api/prompt-templates/${encodeURIComponent(id)}`, {
      method: 'PATCH',
      body: JSON.stringify(patch),
    }),
  deletePromptTemplate: (id: string) =>
    req<{ deleted: string }>(`/api/prompt-templates/${encodeURIComponent(id)}`, {
      method: 'DELETE',
    }),
  uploadPromptTemplateImage: (id: string, image: File | Blob, filename?: string) => {
    const fd = new FormData();
    const name =
      filename || (image instanceof File ? image.name : undefined) || 'example.png';
    fd.append('image', image, name);
    return req<PromptTemplate>(`/api/prompt-templates/${encodeURIComponent(id)}/image`, {
      method: 'POST',
      body: fd,
    });
  },
  deletePromptTemplateImage: (id: string) =>
    req<PromptTemplate>(`/api/prompt-templates/${encodeURIComponent(id)}/image`, {
      method: 'DELETE',
    }),
  saveTrainingTemplateFromJob: (
    jobId: string,
    input?: { name?: string; description?: string }
  ) =>
    req<TrainingTemplate>(
      `/api/training/jobs/${encodeURIComponent(jobId)}/save-template`,
      {
        method: 'POST',
        body: JSON.stringify({
          name: input?.name || '',
          description: input?.description || '',
        }),
      }
    ),
  enqueueTrainingJob: (input: TrainingEnqueueInput) =>
    req<TrainingJob>('/api/training/jobs', {
      method: 'POST',
      body: JSON.stringify(input),
    }),
  continueTrainingJob: (jobId: string, extraEpochs: number, serverId?: string) =>
    req<TrainingJob>(`/api/training/jobs/${encodeURIComponent(jobId)}/continue`, {
      method: 'POST',
      body: JSON.stringify(serverId ? { extraEpochs, serverId } : { extraEpochs }),
    }),
  resumeTrainingJob: (jobId: string) =>
    req<TrainingJob>(`/api/training/jobs/${encodeURIComponent(jobId)}/resume`, {
      method: 'POST',
    }),
  pauseTrainingJob: (jobId: string) =>
    req<TrainingJob>(`/api/training/jobs/${encodeURIComponent(jobId)}/pause`, {
      method: 'POST',
    }),
  stopTrainingJob: (jobId: string, releaseColab?: boolean) =>
    req<TrainingJob>(`/api/training/jobs/${encodeURIComponent(jobId)}/stop`, {
      method: 'POST',
      ...(releaseColab === undefined
        ? {}
        : { body: JSON.stringify({ releaseColab }) }),
    }),
  patchTrainingJobShutdown: (jobId: string, enabled: boolean) =>
    req<TrainingJob>(`/api/training/jobs/${encodeURIComponent(jobId)}/shutdown`, {
      method: 'PATCH',
      body: JSON.stringify({ enabled }),
    }),
  retryTrainingJob: (jobId: string) =>
    req<TrainingJob>(`/api/training/jobs/${encodeURIComponent(jobId)}/retry`, {
      method: 'POST',
    }),
  deleteTrainingJob: (jobId: string) =>
    req<{ deleted: string }>(`/api/training/jobs/${encodeURIComponent(jobId)}`, {
      method: 'DELETE',
    }),
  getRemoteTrainingRuns: (includeHistory = true, manual = false) =>
    req<RemoteTrainingSnapshot>(
      `/api/training/remote-runs?include_history=${includeHistory ? 'true' : 'false'}&manual=${manual ? 'true' : 'false'}`
    ),
  stopRemoteTrainingRun: (serverId: string, releaseColab?: boolean) =>
    req<{ ok: boolean; serverId: string }>(
      `/api/training/remote-runs/${encodeURIComponent(serverId)}/stop`,
      {
        method: 'POST',
        ...(releaseColab === undefined
          ? {}
          : { body: JSON.stringify({ releaseColab }) }),
      }
    ),
  deleteRemoteTrainingRun: (serverId: string, runId: string) =>
    req<{ deleted: string; serverId: string }>(
      `/api/training/remote-runs/${encodeURIComponent(serverId)}/${encodeURIComponent(runId)}`,
      { method: 'DELETE' }
    ),
  getHfBackupConfig: () => req<HfBackupConfig>('/api/training/hf-config'),
  getHfDownloadToken: () => req<{ token: string }>('/api/training/hf-config/token'),
  updateHfBackupConfig: (patch: import('../types/flow').HfBackupConfigPatch) =>
    req<HfBackupConfig>('/api/training/hf-config', {
      method: 'PATCH',
      body: JSON.stringify(patch),
    }),
  syncHfTokenToHost: (serverId?: string, sshHost?: string) =>
    req<NonNullable<HfBackupConfig['tokenSync']>>('/api/training/hf-config/sync-token', {
      method: 'POST',
      body: JSON.stringify({
        ...(serverId ? { serverId } : {}),
        ...(sshHost ? { sshHost } : {}),
      }),
    }),
  getTrainingJobLogs: (jobId: string, since = 0, refresh = false) =>
    req<import('../types/flow').TrainingJobLogsResponse>(
      `/api/training/jobs/${encodeURIComponent(jobId)}/logs?since=${Math.max(0, Math.floor(since))}&refresh=${refresh ? 'true' : 'false'}`
    ),
  uploadTrainingJobToHf: (
    jobId: string,
    executor: 'auto' | 'modal-cpu' | 'fizgig-host' = 'auto',
    targetLora?: string
  ) =>
    req<TrainingJob>(`/api/training/jobs/${encodeURIComponent(jobId)}/upload-hf`, {
      method: 'POST',
      body: JSON.stringify({
        executor,
        ...(targetLora !== undefined ? { targetLora } : {}),
      }),
    }),

  createAgentSession: (model = 'Gemini 2.5 Pro') =>
    req<AgentSession>('/api/agent/sessions', {
      method: 'POST',
      body: JSON.stringify({ model }),
    }),
  patchAgentSession: (id: string, patch: { model?: string; title?: string }) =>
    req<AgentSession>(`/api/agent/sessions/${encodeURIComponent(id)}`, {
      method: 'PATCH',
      body: JSON.stringify(patch),
    }),
  sendAgentMessage: (
    sessionId: string,
    text: string,
    selectedIds: string[],
    activeCollectionId: string | null
  ) =>
    req<{ userMessage: AgentMessage; agentMessage: AgentMessage }>(
      `/api/agent/sessions/${encodeURIComponent(sessionId)}/messages`,
      {
        method: 'POST',
        body: JSON.stringify({ text, selectedIds, activeCollectionId }),
      }
    ),

  listPairingProjects: () => req<PairingProjectSummary[]>('/api/pairing'),
  getPairingState: (collectionId: string) =>
    req<PairingState>(`/api/pairing/${encodeURIComponent(collectionId)}`),
  addPairingPoolAssets: (collectionId: string, side: PairingSide, assetIds: string[]) =>
    req<PairingState>(`/api/pairing/${encodeURIComponent(collectionId)}/pool/assets`, {
      method: 'POST',
      body: JSON.stringify({ side, assetIds }),
    }),
  addPairingPoolFromCollection: (
    collectionId: string,
    side: PairingSide,
    sourceCollectionId: string
  ) =>
    req<PairingState>(`/api/pairing/${encodeURIComponent(collectionId)}/pool/collection`, {
      method: 'POST',
      body: JSON.stringify({ side, sourceCollectionId }),
    }),
  uploadPairingPoolFiles: (
    collectionId: string,
    side: PairingSide,
    files: FileList | File[]
  ) => {
    const fd = new FormData();
    fd.append('side', side);
    Array.from(files).forEach((f) => fd.append('files', f));
    return req<{ uploaded: MediaAsset[]; state: PairingState }>(
      `/api/pairing/${encodeURIComponent(collectionId)}/pool/upload`,
      {
        method: 'POST',
        body: fd,
      }
    );
  },
  removePairingPoolAsset: (collectionId: string, side: PairingSide, assetId: string) =>
    req<PairingState>(
      `/api/pairing/${encodeURIComponent(collectionId)}/pool/${side}/${encodeURIComponent(assetId)}`,
      { method: 'DELETE' }
    ),
  createPairingPair: (
    collectionId: string,
    startAssetId: string,
    endAssetId: string,
    instruction = ''
  ) =>
    req<PairingState>(`/api/pairing/${encodeURIComponent(collectionId)}/pairs`, {
      method: 'POST',
      body: JSON.stringify({ startAssetId, endAssetId, instruction }),
    }),
  pastePairingPairs: (
    collectionId: string,
    pairs: Array<{ startAssetId: string; endAssetId: string; instruction: string }>
  ) =>
    req<{
      created: number;
      skipped: number;
      failures: Array<{ index: number; message: string }>;
      createdAssets: MediaAsset[];
      pairRefs: I2IPairRef[];
    }>(`/api/pairing/${encodeURIComponent(collectionId)}/paste-pairs`, {
      method: 'POST',
      body: JSON.stringify({ pairs }),
    }),
  updatePairingPair: (collectionId: string, pairId: string, instruction: string) =>
    req<PairingState>(
      `/api/pairing/${encodeURIComponent(collectionId)}/pairs/${encodeURIComponent(pairId)}`,
      {
        method: 'PATCH',
        body: JSON.stringify({ instruction }),
      }
    ),
  deletePairingPair: (collectionId: string, pairId: string) =>
    req<PairingState>(
      `/api/pairing/${encodeURIComponent(collectionId)}/pairs/${encodeURIComponent(pairId)}`,
      { method: 'DELETE' }
    ),

  scanImportSources: () => req<ImportScanResult>('/api/import/scan'),
  executeImport: (payload: ImportExecutePayload) =>
    req<{
      collectionsCreated: number;
      assetsImported: number;
      skippedFiles: number;
      trainingJobsImported: number;
      serversImported: number;
      message: string;
      workspace: WorkspaceSnapshot;
    }>('/api/import/execute', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  listAnnotationDatasets: () =>
    req<AnnotationDatasetSummary[]>('/api/annotation-datasets'),

  createPrivacyDetectionJob: (body: {
    assetIds?: string[];
    collectionIds?: string[];
    files?: string[];
    confidence?: number;
    device?: string;
    includeSubcollections?: boolean;
  }) =>
    req<{ job: PrivacyDetectionJob }>('/api/privacy-detection/jobs', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  getPrivacyDetectionJob: (jobId: string) =>
    req<{ job: PrivacyDetectionJob }>(
      `/api/privacy-detection/jobs/${encodeURIComponent(jobId)}`
    ),
  listPrivacyDetectionJobs: (limit = 20) =>
    req<{ jobs: PrivacyDetectionJobSummary[] }>(
      `/api/privacy-detection/jobs?limit=${Math.max(1, Math.min(200, Math.floor(limit)))}`
    ),
  cancelPrivacyDetectionJob: (jobId: string) =>
    req<{ job: PrivacyDetectionJob }>(
      `/api/privacy-detection/jobs/${encodeURIComponent(jobId)}/cancel`,
      { method: 'POST' }
    ),
  getPrivacyDetectionModels: () =>
    req<PrivacyDetectionModelStatus>('/api/privacy-detection/models'),
  downloadPrivacyDetectionModels: () =>
    req<{
      ok: boolean;
      models: Array<Record<string, unknown>>;
      cacheDir: string;
    }>('/api/privacy-detection/models/download', { method: 'POST' }),
  downloadPrivacyDetectionModel: (body: {
    name: string;
    url: string;
    kind: PrivacyDetectionModelKind;
    sha256?: string;
    replace?: boolean;
    overwrite?: boolean;
  }) =>
    req<PrivacyDetectionModelDownloadResult>(
      '/api/privacy-detection/models/download',
      {
        method: 'POST',
        body: JSON.stringify(body),
      }
    ),
  redownloadPrivacyDetectionModel: (modelId: string) =>
    req<PrivacyDetectionModelDownloadResult>(
      `/api/privacy-detection/models/${encodeURIComponent(modelId)}/download`,
      { method: 'POST' }
    ),
  setPrivacyDetectionModelActive: (modelId: string, active: boolean) =>
    req<{
      ok: boolean;
      active: boolean;
      model: PrivacyDetectionManagedModel;
      cacheDir: string;
    }>(
      `/api/privacy-detection/models/${encodeURIComponent(modelId)}`,
      {
        method: 'PATCH',
        body: JSON.stringify({ active }),
      }
    ),
  deletePrivacyDetectionModel: (modelId: string) =>
    req<PrivacyDetectionModelDeleteResult>(
      `/api/privacy-detection/models/${encodeURIComponent(modelId)}`,
      { method: 'DELETE' }
    ),
  savePrivacyDetectionAnnotations: (body: {
    name?: string;
    datasetId?: string;
    parentId?: string | null;
    sourceCollectionId?: string | null;
    model?: string;
    sourceRun?: string;
    jobId?: string;
    assetIds?: string[];
    detections: Array<{
      assetId: string;
      label: string;
      geometry: AnnotationGeometry;
      confidence: number | null;
      model?: string;
      sourceRun?: string;
      reviewed: boolean;
    }>;
  }) =>
    req<PrivacyDetectionSaveResult>('/api/privacy-detection/save', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
};

export function subscribeWorkspaceEvents(
  onEvent: (ev: WorkspaceEvent) => void,
  onReconnect?: () => void
): () => void {
  // EventSource cannot send custom headers, so the active workspace travels as
  // a query param that the backend middleware also reads.
  const wsId = getActiveWorkspaceId();
  const es = new EventSource(wsId ? `/api/events?workspaceId=${encodeURIComponent(wsId)}` : '/api/events');
  const types = [
    'asset.created',
    'asset.updated',
    'collection.updated',
    'pairing.updated',
    'server.updated',
    'training.updated',
    'training.log_updated',
    'training.deleted',
    'upscale.progress',
    'privacy_detection.progress',
    'privacy_detection.result',
    'toast',
  ];
  const handlers: Array<[string, EventListener]> = [];
  for (const t of types) {
    const fn: EventListener = (raw) => {
      try {
        const parsed = JSON.parse((raw as MessageEvent).data) as WorkspaceEvent;
        onEvent(parsed);
      } catch {
        // ignore malformed sse payload
      }
    };
    es.addEventListener(t, fn);
    handlers.push([t, fn]);
  }
  let hadError = false;
  const onError = () => {
    hadError = true;
  };
  const onOpen = () => {
    if (hadError) {
      hadError = false;
      onReconnect?.();
    }
  };
  es.addEventListener('error', onError);
  es.addEventListener('open', onOpen);
  return () => {
    handlers.forEach(([t, fn]) => es.removeEventListener(t, fn));
    es.removeEventListener('error', onError);
    es.removeEventListener('open', onOpen);
    es.close();
  };
}
