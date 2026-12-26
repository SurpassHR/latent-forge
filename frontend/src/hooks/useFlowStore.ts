import { useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react';
import {
  DEFAULT_AGENT_CONFIG,
  DEFAULT_APP_SETTINGS,
  DEFAULT_PROMPT_SETTINGS,
  INITIAL_AGENT_SESSIONS,
  INITIAL_SERVERS,
} from '../data/initialData';
import { apiClient, setActiveWorkspaceId, subscribeWorkspaceEvents } from '../services/apiClient';
import {
  getDatasetTypeMeta,
  type ActiveRoute,
  type AgentConfig,
  type AgentMessage,
  type AgentSession,
  type AnnotationDatasetDetail,
  type AnnotationDatasetSummary,
  type AppSettings,
  type AssetI2iInstruction,
  type CaptionMode,
  type CollectionItem,
  type CollectionSortConfig,
  type CropBox,
  type DatasetScheme,
  type DatasetType,
  type EditorSubMode,
  type I2IPairRef,
  type ImportExecutePayload,
  type MediaAsset,
  type PairingPairItem,
  type PairingSide,
  type PromptSettings,
  type RemoteTrainingHistoryRun,
  type RemoteTrainingRun,
  type ResolvedI2IPair,
  type ServerInstance,
  type ServerKind,
  type SidebarNavItemId,
  type TrainingEnqueueInput,
  type TrainingJob,
  type UpscaleJobState,
  type MaskDeskSeed,
  type WorkspaceItem,
  type WorkspaceSummary,
} from '../types/flow';

const I2I_SINGLE_ASSET_ERROR =
  'I2I 数据集不允许直接放入单张图像，请通过图像配对添加或拆开（删除）Pair';

const DEFAULT_SIDEBAR_ORDER: SidebarNavItemId[] = [
  'library',
  'pairing',
  'trash',
  'privacy',
  'mask',
];

/** Default sidebar width in px; must match the `.project-sidenav` CSS width. */
const DEFAULT_SIDEBAR_WIDTH = 231;
const SIDEBAR_MIN_WIDTH = 168;
const SIDEBAR_MAX_WIDTH = 520;
const DEFAULT_LIBRARY_TREE_HEIGHT = 250;
const LIBRARY_TREE_MIN_HEIGHT = 90;
const LIBRARY_TREE_MAX_HEIGHT = 1200;
const LEGACY_LIBRARY_TREE_MAX_HEIGHT = 460;
const PANEL_SIZES_STORAGE_KEY = 'latent_forge_panel_sizes_v1';

const NAV_STATE_STORAGE_KEY = 'latent_forge_nav_state_v1';
/** Cap the back stack; deep histories add nothing but memory. */
const MAX_NAV_HISTORY = 40;
/** Window in which an identical toast message is treated as a duplicate. */
const TOAST_DEDUPE_MS = 1500;
const VALID_ACTIVE_ROUTES = new Set<ActiveRoute>([
  'home',
  'library',
  'collection',
  'pairing',
  'prompt-templates',
  'templates',
  'training',
  'servers',
  'import',
  'privacy',
  'mask',
  'trash',
  'edit',
]);
const VALID_EDITOR_SUB_MODES = new Set<EditorSubMode>(['view', 'edit', 'crop']);

/** One navigable position. Back must return to the PREVIOUS page, not the
 * parent level, so every route change pushes a full position snapshot. */
export interface NavPosition {
  route: ActiveRoute;
  activeCollectionId: string | null;
  activePairingCollectionId: string | null;
  editingAssetId: string | null;
  editorSubMode: EditorSubMode;
  activeWorkspaceId: string | null;
}

function positionOf(S: FlowStoreState): NavPosition {
  return {
    route: S.route,
    activeCollectionId: S.activeCollectionId,
    activePairingCollectionId: S.activePairingCollectionId,
    editingAssetId: S.editingAssetId,
    editorSubMode: S.editorSubMode,
    activeWorkspaceId: S.activeWorkspaceId,
  };
}

function samePosition(a: NavPosition, b: NavPosition): boolean {
  return (
    a.route === b.route &&
    a.activeCollectionId === b.activeCollectionId &&
    a.activePairingCollectionId === b.activePairingCollectionId &&
    a.editingAssetId === b.editingAssetId &&
    a.editorSubMode === b.editorSubMode &&
    a.activeWorkspaceId === b.activeWorkspaceId
  );
}

interface StoredNavState {
  route: ActiveRoute;
  activeCollectionId: string | null;
  activePairingCollectionId: string | null;
  editingAssetId: string | null;
  editorSubMode: EditorSubMode;
  /** Workspace the user was in; null = on the home page (no workspace). */
  activeWorkspaceId: string | null;
}

const DEFAULT_NAV_STATE: StoredNavState = {
  // A fresh load lands on the workspace home, not inside a workspace: the home
  // page is the top of the hierarchy and the user picks a workspace from there.
  route: 'home',
  activeCollectionId: null,
  activePairingCollectionId: null,
  editingAssetId: null,
  editorSubMode: 'view',
  activeWorkspaceId: null,
};

function readStoredNavState(): StoredNavState {
  if (typeof window === 'undefined') return DEFAULT_NAV_STATE;
  try {
    const raw = window.localStorage.getItem(NAV_STATE_STORAGE_KEY);
    if (!raw) return DEFAULT_NAV_STATE;
    const parsed = JSON.parse(raw) as Partial<StoredNavState>;
    const route =
      typeof parsed.route === 'string' && VALID_ACTIVE_ROUTES.has(parsed.route as ActiveRoute)
        ? (parsed.route as ActiveRoute)
        : 'home';
    const editorSubMode =
      typeof parsed.editorSubMode === 'string' &&
      VALID_EDITOR_SUB_MODES.has(parsed.editorSubMode as EditorSubMode)
        ? (parsed.editorSubMode as EditorSubMode)
        : 'view';
    const activeCollectionId =
      typeof parsed.activeCollectionId === 'string' && parsed.activeCollectionId.trim()
        ? parsed.activeCollectionId
        : null;
    const activePairingCollectionId =
      typeof parsed.activePairingCollectionId === 'string' &&
      parsed.activePairingCollectionId.trim()
        ? parsed.activePairingCollectionId
        : null;
    const editingAssetId =
      typeof parsed.editingAssetId === 'string' && parsed.editingAssetId.trim()
        ? parsed.editingAssetId
        : null;
    // Restoring the workspace is what keeps a refresh inside the workspace the
    // user was working in, instead of dropping back to the primary domain.
    const activeWorkspaceId =
      typeof parsed.activeWorkspaceId === 'string' && parsed.activeWorkspaceId.trim()
        ? parsed.activeWorkspaceId
        : null;
    if (route === 'collection' && !activeCollectionId) {
      return { ...DEFAULT_NAV_STATE, activePairingCollectionId, activeWorkspaceId };
    }
    if (route === 'edit' && !editingAssetId) {
      return {
        ...DEFAULT_NAV_STATE,
        route: activeCollectionId ? 'collection' : 'library',
        activeCollectionId,
        activePairingCollectionId,
        activeWorkspaceId,
      };
    }
    return {
      route,
      activeCollectionId,
      activePairingCollectionId,
      editingAssetId,
      editorSubMode,
      activeWorkspaceId,
    };
  } catch {
    return DEFAULT_NAV_STATE;
  }
}

function writeStoredNavState(state: StoredNavState): void {
  if (typeof window === 'undefined') return;
  try {
    window.localStorage.setItem(NAV_STATE_STORAGE_KEY, JSON.stringify(state));
  } catch {
    // Ignore storage quota or privacy-mode errors.
  }
}

interface StoredPanelSizes {
  libraryTreeHeight: number;
  libraryTreeAutoFit: boolean;
  sidebarWidth: number;
}

function clampPanelSize(value: number, min: number, max: number): number {
  return Math.max(min, Math.min(max, Math.round(value)));
}

function readStoredPanelSizes(): StoredPanelSizes {
  const fallback: StoredPanelSizes = {
    libraryTreeHeight: DEFAULT_LIBRARY_TREE_HEIGHT,
    libraryTreeAutoFit: true,
    sidebarWidth: DEFAULT_SIDEBAR_WIDTH,
  };
  if (typeof window === 'undefined') return fallback;
  try {
    const raw = window.localStorage.getItem(PANEL_SIZES_STORAGE_KEY);
    if (!raw) return fallback;
    const parsed = JSON.parse(raw) as Partial<StoredPanelSizes>;
    const libraryTreeHeight =
      typeof parsed.libraryTreeHeight === 'number' && Number.isFinite(parsed.libraryTreeHeight)
        ? clampPanelSize(
            parsed.libraryTreeHeight,
            LIBRARY_TREE_MIN_HEIGHT,
            LIBRARY_TREE_MAX_HEIGHT
          )
        : fallback.libraryTreeHeight;
    const storedAutoFit =
      typeof parsed.libraryTreeAutoFit === 'boolean' ? parsed.libraryTreeAutoFit : true;
    return {
      libraryTreeHeight,
      libraryTreeAutoFit:
        storedAutoFit || libraryTreeHeight >= LEGACY_LIBRARY_TREE_MAX_HEIGHT,
      sidebarWidth:
        typeof parsed.sidebarWidth === 'number' && Number.isFinite(parsed.sidebarWidth)
          ? clampPanelSize(parsed.sidebarWidth, SIDEBAR_MIN_WIDTH, SIDEBAR_MAX_WIDTH)
          : fallback.sidebarWidth,
    };
  } catch {
    return fallback;
  }
}

function writeStoredPanelSizes(next: StoredPanelSizes): void {
  if (typeof window === 'undefined') return;
  try {
    window.localStorage.setItem(PANEL_SIZES_STORAGE_KEY, JSON.stringify(next));
  } catch {
    // Ignore storage quota or privacy-mode errors.
  }
}

function normalizeSidebarOrder(raw?: SidebarNavItemId[]): SidebarNavItemId[] {
  // 训练队列 / 服务在线 are fixed global entries rendered right above 收起
  // (outside the draggable order); only the workspace-domain items below are
  // sortable, so those two ids are filtered out of the persisted order.
  const valid: SidebarNavItemId[] = [
    'library',
    'pairing',
    'trash',
    'privacy',
    'mask',
  ];
  const order: SidebarNavItemId[] = [];
  if (Array.isArray(raw)) {
    for (const item of raw) {
      if (valid.includes(item) && !order.includes(item)) order.push(item);
    }
  }
  for (const item of DEFAULT_SIDEBAR_ORDER) {
    if (!order.includes(item)) {
      if (item === 'pairing' && order.includes('library')) {
        order.splice(order.indexOf('library') + 1, 0, item);
      } else {
        order.push(item);
      }
    }
  }
  // 库 is pinned to the top: its position cannot be reordered.
  if (order.includes('library') && order[0] !== 'library') {
    order.splice(order.indexOf('library'), 1);
    order.unshift('library');
  }
  return order;
}

export interface ToastItem {
  id: string;
  message: string;
  undo?: () => void;
  /** Emission time, used to collapse duplicate messages. */
  createdAt: number;
}

const DEFAULT_COLLECTION_SORT: CollectionSortConfig = {
  field: 'updated',
  direction: 'desc',
};

const DATASET_TYPE_SORT_RANK: Record<DatasetType, number> = {
  t2i: 0,
  i2i: 1,
  i2i_val: 2,
  normal: 3,
  annotation: 4,
};

function syncAssetsWithUpscaleJob(
  prev: MediaAsset[],
  job: UpscaleJobState | null
): MediaAsset[] {
  const isActive = Boolean(job && (job.status === 'running' || job.status === 'canceling'));
  if (!isActive || !job) {
    let changed = false;
    const cleared = prev.map((a) => {
      if (!a.upscaling && !a.upscaleStage) return a;
      changed = true;
      return { ...a, upscaling: false, upscaleStage: undefined };
    });
    return changed ? cleared : prev;
  }
  const pendingSet = new Set(job.pendingIds || []);
  let changed = false;
  const next = prev.map((a) => {
    if (a.id === job.currentAssetId) {
      if (
        a.upscaling &&
        a.upscaleProgress === job.currentPercent &&
        a.upscaleStage === job.currentStage
      ) {
        return a;
      }
      changed = true;
      return {
        ...a,
        upscaling: true,
        upscaleProgress: job.currentPercent,
        upscaleStage: job.currentStage,
      };
    }
    if (pendingSet.has(a.id)) {
      if (a.upscaling && a.upscaleProgress === 0 && a.upscaleStage === '排队中…') {
        return a;
      }
      changed = true;
      return {
        ...a,
        upscaling: true,
        upscaleProgress: 0,
        upscaleStage: '排队中…',
      };
    }
    if (a.upscaling || a.upscaleStage) {
      changed = true;
      return { ...a, upscaling: false, upscaleStage: undefined };
    }
    return a;
  });
  return changed ? next : prev;
}

function normalizeAnnotationDetail(detail: AnnotationDatasetDetail): AnnotationDatasetDetail {
  return {
    ...detail,
    assets: (detail.assets || []).map((asset) => ({
      ...asset,
      thumbnailUrl: asset.thumbnailUrl || '',
      annotationCollectionId: detail.collectionId,
    })),
  };
}

function upsertById<T extends { id: string }>(list: T[], item: T, prepend = false): T[] {
  const exists = list.some((x) => x.id === item.id);
  if (exists) return list.map((x) => (x.id === item.id ? item : x));
  return prepend ? [item, ...list] : [...list, item];
}

// ---------------------------------------------------------------------------
// Module-level singleton store.
//
// useFlowStore used to keep every piece of state inside the hook, so each
// mounted App component got its own independent copy. Vite HMR (and StrictMode
// double-mounting) left several stale hook instances alive in one document:
// workspace hydration wrote 460 assets into one instance while the rendered
// UI and the global keyboard handler read/wrote another, which is why
// Cmd/Ctrl+A appeared dead in some browser tabs. State and refs now live here
// once per module, and every hook mount subscribes to the same store.
// ---------------------------------------------------------------------------
interface FlowStoreState {
  version: number;
  subs: Set<() => void>;
  projectTitle: string;
  projectCoverId: string | null;
  workspaces: WorkspaceItem[];
  activeWorkspaceId: string | null;
  workspaceSummaries: WorkspaceSummary[];
  assets: MediaAsset[];
  collections: CollectionItem[];
  i2iPairs: I2IPairRef[];
  annotationDatasets: Record<string, AnnotationDatasetDetail>;
  annotationSummaries: Record<string, AnnotationDatasetSummary>;
  appSettings: AppSettings;
  promptSettings: PromptSettings;
  agentConfig: AgentConfig;
  servers: ServerInstance[];
  trainingJobs: TrainingJob[];
  remoteActiveRuns: RemoteTrainingRun[];
  remoteHistoryRuns: RemoteTrainingHistoryRun[];
  remoteTrainingLoading: boolean;
  upscaleJob: UpscaleJobState | null;
  agentSessions: AgentSession[];
  activeAgentSessionId: string;
  maskDeskSeed: MaskDeskSeed | null;
  route: ActiveRoute;
  activeCollectionId: string | null;
  activePairingCollectionId: string | null;
  pairingRefreshTick: number;
  editingAssetId: string | null;
  editorSubMode: EditorSubMode;
  sidebarCollapsed: boolean;
  libraryTreeExpanded: boolean;
  libraryTreeHeight: number;
  /** Whether the library tree fills all available vertical space until manually resized. */
  libraryTreeAutoFit: boolean;
  /** User-resized width of the sidebar column; must match the sidebar's CSS width. */
  sidebarWidth: number;
  sidebarOrder: SidebarNavItemId[];
  selectedIds: string[];
  promptText: string;
  promptAttachments: string[];
  startFrameId: string | null;
  endFrameId: string | null;
  toasts: ToastItem[];
  hydrated: boolean;
  hydratedRef: { current: boolean };
  navStateRef: { current: StoredNavState };
  /** True navigation history: every visited position, oldest first. */
  navHistory: NavPosition[];
  lastRemoteFetchAtRef: { current: number };
  remoteFetchInFlightRef: { current: Promise<void> | null };
  upscaleActiveRef: { current: boolean };
  hasActiveLocalTrainingRef: { current: boolean };
}

function createStoreState(): FlowStoreState {
  const initialNav = readStoredNavState();
  const initialPanelSizes = readStoredPanelSizes();
  return {
    version: 0,
    subs: new Set(),
    projectTitle: 'Latent Forge 工作区',
    projectCoverId: null,
    workspaces: [],
    activeWorkspaceId: initialNav.activeWorkspaceId,
    workspaceSummaries: [],
    assets: [],
    collections: [],
    i2iPairs: [],
    annotationDatasets: {},
    annotationSummaries: {},
    appSettings: DEFAULT_APP_SETTINGS,
    promptSettings: DEFAULT_PROMPT_SETTINGS,
    agentConfig: DEFAULT_AGENT_CONFIG,
    servers: INITIAL_SERVERS,
    trainingJobs: [],
    remoteActiveRuns: [],
    remoteHistoryRuns: [],
    remoteTrainingLoading: false,
    upscaleJob: null,
    agentSessions: INITIAL_AGENT_SESSIONS,
    activeAgentSessionId: INITIAL_AGENT_SESSIONS[0]?.id || 'ses-default-1',
    maskDeskSeed: null,
    route: initialNav.route,
    activeCollectionId: initialNav.activeCollectionId,
    activePairingCollectionId: initialNav.activePairingCollectionId,
    pairingRefreshTick: 0,
    editingAssetId: initialNav.editingAssetId,
    editorSubMode: initialNav.editorSubMode,
    sidebarCollapsed: false,
    libraryTreeExpanded: true,
    libraryTreeHeight: initialPanelSizes.libraryTreeHeight,
    libraryTreeAutoFit: initialPanelSizes.libraryTreeAutoFit,
    sidebarWidth: initialPanelSizes.sidebarWidth,
    sidebarOrder: DEFAULT_SIDEBAR_ORDER,
    selectedIds: [],
    promptText: '',
    promptAttachments: [],
    startFrameId: null,
    endFrameId: null,
    toasts: [],
    hydrated: false,
    hydratedRef: { current: false },
    navStateRef: { current: initialNav },
    navHistory: [],
    lastRemoteFetchAtRef: { current: 0 },
    remoteFetchInFlightRef: { current: null },
    upscaleActiveRef: { current: false },
    hasActiveLocalTrainingRef: { current: false },
  };
}

let singletonStore: FlowStoreState | null = null;
let maskDeskSeedSeq = 0;

function getSingleton(): FlowStoreState {
  if (!singletonStore) singletonStore = createStoreState();
  return singletonStore;
}

function setField<K extends keyof FlowStoreState>(
  key: K,
  value: FlowStoreState[K] | ((prev: FlowStoreState[K]) => FlowStoreState[K])
): void {
  const S = getSingleton();
  const prev = S[key];
  const next =
    typeof value === 'function'
      ? (value as (p: FlowStoreState[K]) => FlowStoreState[K])(prev)
      : value;
  if (next === prev) return;
  (S as unknown as Record<string, unknown>)[key as string] = next;
  S.version += 1;
  for (const cb of [...S.subs]) cb();
}

export function useFlowStore() {
  // ---- module-level singleton store -------------------------------------
  // Vite HMR (and any future double-mount) used to create several independent
  // hook instances per document: hydration wrote assets into one instance
  // while the rendered UI (and keyboard handlers) read another, so Cmd/Ctrl+A
  // selected into a store nobody was displaying. Keeping state, refs and the
  // hydrate/SSE effect in module scope makes every mount share one store.
  const S = getSingleton();
  useSyncExternalStore(
    (cb) => {
      S.subs.add(cb);
      return () => S.subs.delete(cb);
    },
    () => S.version,
    () => S.version
  );

  const {
    projectTitle,
    projectCoverId,
    workspaces,
    activeWorkspaceId,
    workspaceSummaries,
    assets,
    collections,
    i2iPairs,
    annotationDatasets,
    annotationSummaries,
    appSettings,
    promptSettings,
    agentConfig,
    servers,
    trainingJobs,
    remoteActiveRuns,
    remoteHistoryRuns,
    remoteTrainingLoading,
    upscaleJob,
    agentSessions,
    activeAgentSessionId,
    maskDeskSeed,
    route,
    activeCollectionId,
    activePairingCollectionId,
    pairingRefreshTick,
    editingAssetId,
    editorSubMode,
    sidebarCollapsed,
    libraryTreeExpanded,
    libraryTreeHeight,
    libraryTreeAutoFit,
    sidebarWidth,
    sidebarOrder,
    selectedIds,
    promptText,
    promptAttachments,
    startFrameId,
    endFrameId,
    toasts,
    hydrated,
    hydratedRef,
    navStateRef,
    lastRemoteFetchAtRef,
    remoteFetchInFlightRef,
    upscaleActiveRef,
    hasActiveLocalTrainingRef,
  } = S;

  // ---- singleton state field accessors (shared across all mounts) -------
  const setProjectTitleState = useCallback(
    (v: string | ((prev: string) => string)) => setField('projectTitle', v),
    [S]
  );
  const setProjectCoverIdState = useCallback(
    (v: string | null | ((prev: string | null) => string | null)) => setField('projectCoverId', v),
    [S]
  );
  const setWorkspacesState = useCallback(
    (v: WorkspaceItem[] | ((prev: WorkspaceItem[]) => WorkspaceItem[])) => setField('workspaces', v),
    [S]
  );
  const setActiveWorkspaceIdState = useCallback(
    (v: string | null) => setField('activeWorkspaceId', v),
    [S]
  );
  const setWorkspaceSummariesState = useCallback(
    (v: WorkspaceSummary[] | ((prev: WorkspaceSummary[]) => WorkspaceSummary[])) =>
      setField('workspaceSummaries', v),
    [S]
  );
  const setAssets = useCallback(
    (v: MediaAsset[] | ((prev: MediaAsset[]) => MediaAsset[])) => setField('assets', v),
    [S]
  );
  const setCollections = useCallback(
    (v: CollectionItem[] | ((prev: CollectionItem[]) => CollectionItem[])) =>
      setField('collections', v),
    [S]
  );
  const setI2IPairs = useCallback(
    (v: I2IPairRef[] | ((prev: I2IPairRef[]) => I2IPairRef[])) => setField('i2iPairs', v),
    [S]
  );
  const setAnnotationDatasets = useCallback(
    (v: Record<string, AnnotationDatasetDetail> | ((prev: Record<string, AnnotationDatasetDetail>) => Record<string, AnnotationDatasetDetail>)) =>
      setField('annotationDatasets', v),
    [S]
  );
  const setAnnotationSummaries = useCallback(
    (v: Record<string, AnnotationDatasetSummary> | ((prev: Record<string, AnnotationDatasetSummary>) => Record<string, AnnotationDatasetSummary>)) =>
      setField('annotationSummaries', v),
    [S]
  );
  const setAppSettingsState = useCallback(
    (v: AppSettings | ((prev: AppSettings) => AppSettings)) => setField('appSettings', v),
    [S]
  );
  const setPromptSettingsState = useCallback(
    (v: PromptSettings | ((prev: PromptSettings) => PromptSettings)) => setField('promptSettings', v),
    [S]
  );
  const setAgentConfigState = useCallback(
    (v: AgentConfig | ((prev: AgentConfig) => AgentConfig)) => setField('agentConfig', v),
    [S]
  );
  const setServers = useCallback(
    (v: ServerInstance[] | ((prev: ServerInstance[]) => ServerInstance[])) => setField('servers', v),
    [S]
  );
  const setTrainingJobs = useCallback(
    (v: TrainingJob[] | ((prev: TrainingJob[]) => TrainingJob[])) => setField('trainingJobs', v),
    [S]
  );
  const setRemoteActiveRuns = useCallback(
    (v: RemoteTrainingRun[] | ((prev: RemoteTrainingRun[]) => RemoteTrainingRun[])) =>
      setField('remoteActiveRuns', v),
    [S]
  );
  const setRemoteHistoryRuns = useCallback(
    (v: RemoteTrainingHistoryRun[] | ((prev: RemoteTrainingHistoryRun[]) => RemoteTrainingHistoryRun[])) =>
      setField('remoteHistoryRuns', v),
    [S]
  );
  const setRemoteTrainingLoading = useCallback(
    (v: boolean | ((prev: boolean) => boolean)) => setField('remoteTrainingLoading', v),
    [S]
  );
  const setUpscaleJob = useCallback(
    (v: UpscaleJobState | null | ((prev: UpscaleJobState | null) => UpscaleJobState | null)) =>
      setField('upscaleJob', v),
    [S]
  );
  const setAgentSessions = useCallback(
    (v: AgentSession[] | ((prev: AgentSession[]) => AgentSession[])) => setField('agentSessions', v),
    [S]
  );
  const setActiveAgentSessionId = useCallback(
    (v: string | ((prev: string) => string)) => setField('activeAgentSessionId', v),
    [S]
  );
  // Record the position BEFORE a route change so 返回上一页 can return to the
  // page the user actually came from (not its parent level).
  const pushNavHistory = useCallback(
    () => {
      const prevHistory = S.navHistory;
      const last = prevHistory[prevHistory.length - 1];
      const current = positionOf(S);
      if (last && samePosition(last, current)) return;
      const next = [...prevHistory, current].slice(-MAX_NAV_HISTORY);
      if (next.length !== prevHistory.length) setField('navHistory', next);
    },
    [S]
  );

  const setRoute = useCallback(
    (v: ActiveRoute | ((prev: ActiveRoute) => ActiveRoute)) => {
      // Navigating to the workspace home always clears the open collection and
      // selection so the homepage never inherits a stale sub-view context.
      setField('route', (prev) => {
        const next = typeof v === 'function' ? v(prev) : v;
        if (next === prev) return next;
        if (next === 'home' && prev !== 'home') {
          setField('activeCollectionId', null);
          setField('selectedIds', []);
        }
        return next;
      });
    },
    [S]
  );
  // Keep the back stack in sync with whatever position the app is in, so 返回
  // can walk real pages even when navigation changed fields directly.
  useEffect(() => {
    if (!hydrated) return;
    pushNavHistory();
  }, [
    hydrated,
    pushNavHistory,
    S.route,
    S.activeCollectionId,
    S.activePairingCollectionId,
    S.editingAssetId,
    S.editorSubMode,
    S.activeWorkspaceId,
  ]);

  // Persist the navigation position so a refresh lands where the user was.
  // The home page is the default; an explicit visit is what moves us elsewhere.
  useEffect(() => {
    if (!hydrated) return;
    writeStoredNavState({
      route: S.route,
      activeCollectionId: S.activeCollectionId,
      activePairingCollectionId: S.activePairingCollectionId,
      editingAssetId: S.editingAssetId,
      editorSubMode: S.editorSubMode,
      activeWorkspaceId: S.activeWorkspaceId,
    });
  }, [
    S.route,
    S.activeCollectionId,
    S.activePairingCollectionId,
    S.editingAssetId,
    S.editorSubMode,
    S.activeWorkspaceId,
  ]);

  const setActiveCollectionId = useCallback(
    (v: string | null | ((prev: string | null) => string | null)) => setField('activeCollectionId', v),
    [S]
  );
  const setActivePairingCollectionId = useCallback(
    (v: string | null | ((prev: string | null) => string | null)) =>
      setField('activePairingCollectionId', v),
    [S]
  );
  const setPairingRefreshTick = useCallback(
    (v: number | ((prev: number) => number)) => setField('pairingRefreshTick', v),
    [S]
  );
  const setEditingAssetId = useCallback(
    (v: string | null | ((prev: string | null) => string | null)) => setField('editingAssetId', v),
    [S]
  );
  const setEditorSubMode = useCallback(
    (v: EditorSubMode | ((prev: EditorSubMode) => EditorSubMode)) => setField('editorSubMode', v),
    [S]
  );
  const setSidebarCollapsed = useCallback(
    (v: boolean | ((prev: boolean) => boolean)) => setField('sidebarCollapsed', v),
    [S]
  );
  const setLibraryTreeExpanded = useCallback(
    (v: boolean | ((prev: boolean) => boolean)) => setField('libraryTreeExpanded', v),
    [S]
  );
  const setLibraryTreeHeight = useCallback(
    (v: number | ((prev: number) => number)) => {
      setField('libraryTreeAutoFit', false);
      setField('libraryTreeHeight', (prev) => {
        const raw = typeof v === 'function' ? v(prev) : v;
        const next = clampPanelSize(
          raw,
          LIBRARY_TREE_MIN_HEIGHT,
          LIBRARY_TREE_MAX_HEIGHT
        );
        writeStoredPanelSizes({
          libraryTreeHeight: next,
          libraryTreeAutoFit: false,
          sidebarWidth: S.sidebarWidth,
        });
        return next;
      });
    },
    [S]
  );
  const setSidebarWidth = useCallback(
    (v: number | ((prev: number) => number)) =>
      setField('sidebarWidth', (prev) => {
        const raw = typeof v === 'function' ? v(prev) : v;
        const next = clampPanelSize(raw, SIDEBAR_MIN_WIDTH, SIDEBAR_MAX_WIDTH);
        writeStoredPanelSizes({
          libraryTreeHeight: S.libraryTreeHeight,
          libraryTreeAutoFit: S.libraryTreeAutoFit,
          sidebarWidth: next,
        });
        return next;
      }),
    [S]
  );
  const setSidebarOrderState = useCallback(
    (v: SidebarNavItemId[] | ((prev: SidebarNavItemId[]) => SidebarNavItemId[])) =>
      setField('sidebarOrder', v),
    [S]
  );
  const setSelectedIds = useCallback(
    (v: string[] | ((prev: string[]) => string[])) => setField('selectedIds', v),
    [S]
  );
  const setPromptText = useCallback(
    (v: string | ((prev: string) => string)) => setField('promptText', v),
    [S]
  );
  const setPromptAttachments = useCallback(
    (v: string[] | ((prev: string[]) => string[])) => setField('promptAttachments', v),
    [S]
  );
  const setStartFrameId = useCallback(
    (v: string | null | ((prev: string | null) => string | null)) => setField('startFrameId', v),
    [S]
  );
  const setEndFrameId = useCallback(
    (v: string | null | ((prev: string | null) => string | null)) => setField('endFrameId', v),
    [S]
  );
  const setToasts = useCallback(
    (v: ToastItem[] | ((prev: ToastItem[]) => ToastItem[])) => setField('toasts', v),
    [S]
  );
  const setCollectionSortState = useCallback(
    (v: CollectionSortConfig) =>
      setField('appSettings', (prev) => ({ ...prev, collectionSort: v })),
    [S]
  );

  // Identical messages inside a short window collapse into ONE toast: the same
  // action can report through both the local call and an SSE echo, and two
  // stacked copies of “工作区已重命名为…” read as a bug.
  const showToast = useCallback((message: string, undo?: () => void) => {
    const id = `toast-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`;
    let collapsed = false;
    setToasts((prev) => {
      const recent = prev[prev.length - 1];
      if (
        recent &&
        recent.message === message &&
        !recent.undo &&
        Date.now() - recent.createdAt < TOAST_DEDUPE_MS
      ) {
        collapsed = true;
        return prev;
      }
      return [...prev, { id, message, undo, createdAt: Date.now() }];
    });
    if (collapsed) return;
    setTimeout(() => {
      setToasts((prev) => prev.filter((t) => t.id !== id));
    }, 3600);
  }, []);

  const dismissToast = useCallback((id: string) => {
    setToasts((prev) => prev.filter((t) => t.id !== id));
  }, []);

  const applySnapshot = useCallback((snap: Awaited<ReturnType<typeof apiClient.getWorkspace>>) => {
    setProjectTitleState(snap.projectTitle || 'Latent Forge 工作区');
    setProjectCoverIdState(snap.projectCoverId ?? null);
    setWorkspacesState(Array.isArray(snap.workspaces) ? snap.workspaces : []);
    // Keep the apiClient workspace scope in sync with the snapshot's workspace
    // list. The snapshot always carries the registry, so adopt the workspace the
    // backend reports as active (null = none selected) rather than defaulting to
    // the primary: a refresh must not silently drop us into the primary domain.
    const listed = snap.workspaces || [];
    const nextId =
      typeof snap.activeWorkspaceId === 'string' &&
      listed.some((w) => w.id === snap.activeWorkspaceId)
        ? snap.activeWorkspaceId
        : null;
    setActiveWorkspaceId(nextId);
    setActiveWorkspaceIdState(nextId);
    setSidebarOrderState(normalizeSidebarOrder(snap.sidebarOrder));
    const incomingAppSettings: AppSettings = {
      ...DEFAULT_APP_SETTINGS,
      ...snap.appSettings,
    };
    if (!incomingAppSettings.canvasCollectionSort && incomingAppSettings.collectionSort) {
      incomingAppSettings.canvasCollectionSort = { ...incomingAppSettings.collectionSort };
    }
    setAppSettingsState(incomingAppSettings);
    setPromptSettingsState({ ...DEFAULT_PROMPT_SETTINGS, ...snap.promptSettings });
    setAgentConfigState({ ...DEFAULT_AGENT_CONFIG, ...snap.agentConfig });
    setAssets(syncAssetsWithUpscaleJob(snap.assets || [], snap.upscaleJob ?? null));
    setCollections(snap.collections || []);
    setI2IPairs(snap.i2iPairs || []);
    setServers(snap.servers || []);
    setTrainingJobs(snap.trainingJobs || []);
    upscaleActiveRef.current = Boolean(
      snap.upscaleJob && (snap.upscaleJob.status === 'running' || snap.upscaleJob.status === 'canceling')
    );
    setUpscaleJob(snap.upscaleJob ?? null);
    if (snap.agentSessions && snap.agentSessions.length > 0) {
      setAgentSessions(snap.agentSessions);
      setActiveAgentSessionId((curr) =>
        snap.agentSessions.some((s) => s.id === curr) ? curr : snap.agentSessions[0].id
      );
    }
  }, []);

  const refreshWorkspace = useCallback(async () => {
    try {
      const snap = await apiClient.getWorkspace();
      applySnapshot(snap);
    } catch {
      // Keep the current snapshot when a background refresh fails.
    }
  }, [applySnapshot]);

  const loadAnnotationDataset = useCallback(
    async (collectionId: string, opts?: { silent?: boolean }) => {
      try {
        const detail = await apiClient.getAnnotationDataset(collectionId);
        const normalized = normalizeAnnotationDetail(detail);
        setAnnotationDatasets((prev) => ({ ...prev, [collectionId]: normalized }));
        return normalized;
      } catch (err) {
        if (!opts?.silent) {
          showToast(
            `加载标注数据集失败：${err instanceof Error ? err.message : String(err)}`
          );
        }
        return null;
      }
    },
    [showToast]
  );

  const loadAnnotationSummaries = useCallback(async () => {
    try {
      const list = await apiClient.getAnnotationDatasets();
      setAnnotationSummaries(
        Object.fromEntries(list.map((item) => [item.collectionId, item]))
      );
    } catch {
      // Collection cards can fall back to zero until the detail is opened.
    }
  }, []);

  const refreshRemoteTrainingRuns = useCallback(
    async (includeHistory = true, silent = false, force = false, manual = false) => {
      if (
        !force &&
        silent &&
        lastRemoteFetchAtRef.current > 0 &&
        Date.now() - lastRemoteFetchAtRef.current < 5000
      ) {
        return;
      }
      if (remoteFetchInFlightRef.current && !force) {
        return remoteFetchInFlightRef.current;
      }
      const task = (async () => {
        if (!silent) setRemoteTrainingLoading(true);
        try {
          const snap = await apiClient.getRemoteTrainingRuns(includeHistory, manual);
          setRemoteActiveRuns(snap.activeRuns || []);
          if (includeHistory) {
            setRemoteHistoryRuns(snap.historyRuns || []);
          }
          lastRemoteFetchAtRef.current = Date.now();
        } catch (err) {
          if (!silent) {
            showToast(`同步远端训练失败：${err instanceof Error ? err.message : String(err)}`);
          }
        } finally {
          if (!silent) setRemoteTrainingLoading(false);
          remoteFetchInFlightRef.current = null;
        }
      })();
      remoteFetchInFlightRef.current = task;
      return task;
    },
    [showToast]
  );

  useEffect(() => {
    hasActiveLocalTrainingRef.current = trainingJobs.some(
      (j) =>
        j.phase === 'modal_starting' ||
        j.phase === 'uploading' ||
        j.phase === 'training'
    );
  }, [trainingJobs]);

  const refreshWorkspaceSummaries = useCallback(async () => {
    try {
      const res = await apiClient.listWorkspaceSummaries();
      setWorkspaceSummariesState(res.summaries || []);
    } catch {
      // Keep the current summaries when unreachable.
    }
  }, []);

  // Hydrate from FastAPI + subscribe to SSE
  useEffect(() => {
    let active = true;
    // Scope the very first request to the workspace restored from the previous
    // session; without this the backend would resolve the primary workspace and
    // a refresh would silently drop the user out of the workspace they were in.
    apiClient.setActiveWorkspaceId(S.activeWorkspaceId);
    apiClient
      .getWorkspace()
      .then((snap) => {
        if (!active) return;
        hydratedRef.current = true;
        setField('hydrated', true);
        applySnapshot(snap);
        const nav = navStateRef.current;
        const liveCollections = new Set(
          (snap.collections || []).filter((c) => !c.trashed).map((c) => c.id)
        );
        const liveAssets = new Set(
          (snap.assets || []).filter((a) => !a.trashed).map((a) => a.id)
        );
        const validCollectionId =
          nav.activeCollectionId && liveCollections.has(nav.activeCollectionId)
            ? nav.activeCollectionId
            : null;
        if (nav.activeCollectionId && !validCollectionId) {
          setActiveCollectionId(null);
        }
        if (nav.activePairingCollectionId && !liveCollections.has(nav.activePairingCollectionId)) {
          setActivePairingCollectionId(null);
        }
        if (nav.route === 'collection' && !validCollectionId) {
          setRoute('library');
        } else if (nav.route === 'edit' && (!nav.editingAssetId || !liveAssets.has(nav.editingAssetId))) {
          setEditingAssetId(null);
          setEditorSubMode('view');
          setRoute(validCollectionId ? 'collection' : 'library');
        }
        void loadAnnotationSummaries();
        const activeAnnotationCol = (snap.collections || []).find(
          (c) => c.id === nav.activeCollectionId && c.datasetType === 'annotation'
        );
        if (activeAnnotationCol) {
          void loadAnnotationDataset(activeAnnotationCol.id, { silent: true });
        }
        const hasActiveJob = (snap.trainingJobs || []).some(
          (j) =>
            j.phase === 'modal_starting' ||
            j.phase === 'uploading' ||
            j.phase === 'training'
        );
        if (hasActiveJob) {
          void refreshRemoteTrainingRuns(true, true, true, false);
        }
        // Load per-workspace summaries for the home page card grid.
        void refreshWorkspaceSummaries();
      })
      .catch((err) => {
        showToast(`无法连接后端服务：${err instanceof Error ? err.message : String(err)}`);
      });

    const onAnnotationUpdated = (raw: Event) => {
      if (!active) return;
      const detail = (raw as CustomEvent<{ collectionId?: string }>).detail;
      if (detail?.collectionId) {
        void loadAnnotationDataset(detail.collectionId, { silent: true });
      }
      void loadAnnotationSummaries();
    };
    window.addEventListener('lf:annotation-updated', onAnnotationUpdated);

    const unsubscribe = subscribeWorkspaceEvents(
      (ev) => {
        if (!active) return;
        const p = ev.payload;
        if (ev.type === 'asset.created' && p.asset) {
          setAssets((prev) => upsertById(prev, p.asset as MediaAsset, true));
        } else if (ev.type === 'asset.updated' && p.asset) {
          setAssets((prev) => upsertById(prev, p.asset as MediaAsset));
          setPairingRefreshTick((t) => t + 1);
        } else if (ev.type === 'collection.updated' && p.collection) {
          setCollections((prev) => upsertById(prev, p.collection as CollectionItem, true));
        } else if (ev.type === 'pairing.updated') {
          if (typeof p.collectionId === 'string' && Array.isArray(p.pairs)) {
            const cid = p.collectionId;
            const nextRows = p.pairs as I2IPairRef[];
            setI2IPairs((prev) => [
              ...prev.filter((r) => r.collectionId !== cid),
              ...nextRows,
            ]);
          }
          setPairingRefreshTick((t) => t + 1);
        } else if (ev.type === 'server.updated' && p.server) {
          setServers((prev) => upsertById(prev, p.server as ServerInstance));
        } else if (ev.type === 'training.updated' && p.job) {
          setTrainingJobs((prev) => upsertById(prev, p.job as TrainingJob, true));
        } else if (ev.type === 'training.deleted' && typeof p.id === 'string') {
          setTrainingJobs((prev) => prev.filter((j) => j.id !== p.id));
        } else if (ev.type === 'upscale.progress' && p.job) {
          const job = p.job as UpscaleJobState;
          upscaleActiveRef.current = job.status === 'running' || job.status === 'canceling';
          setUpscaleJob(job);
          setAssets((prev) => syncAssetsWithUpscaleJob(prev, job));
        } else if (ev.type === 'toast' && typeof p.message === 'string') {
          showToast(p.message);
        }
      },
      () => {
        if (!active) return;
        if (hasActiveLocalTrainingRef.current) {
          void refreshRemoteTrainingRuns(false, true, true, false);
        }
        if (!upscaleActiveRef.current) return;
        apiClient
          .getUpscaleJob()
          .then((res) => {
            if (!active) return;
            const nextJob = res.job ?? null;
            upscaleActiveRef.current = Boolean(
              nextJob && (nextJob.status === 'running' || nextJob.status === 'canceling')
            );
            setUpscaleJob(nextJob);
            setAssets((prev) => syncAssetsWithUpscaleJob(prev, nextJob));
          })
          .catch(() => {});
      }
    );

    return () => {
      active = false;
      window.removeEventListener('lf:annotation-updated', onAnnotationUpdated);
      unsubscribe();
    };
  }, [
    applySnapshot,
    loadAnnotationDataset,
    loadAnnotationSummaries,
    refreshRemoteTrainingRuns,
    refreshWorkspaceSummaries,
    showToast,
  ]);

  useEffect(() => {
    upscaleActiveRef.current = Boolean(
      upscaleJob && (upscaleJob.status === 'running' || upscaleJob.status === 'canceling')
    );
  }, [upscaleJob]);

  // Persistent workspace preference setters
  const setProjectTitle = useCallback((val: string) => {
    const trimmed = val.trim() || 'Latent Forge 工作区';
    setProjectTitleState(trimmed);
    apiClient.patchWorkspacePrefs({ projectTitle: trimmed }).catch(() => {});
  }, []);

  const setProjectCoverId = useCallback((val: string | null) => {
    setProjectCoverIdState(val);
    apiClient.patchWorkspacePrefs({ projectCoverId: val }).catch(() => {});
  }, []);

  // ---- Workspaces (top-level data domains, backed by the registry) -------
  // The workspace list and the active workspace live in the backend registry;
  // switching a workspace re-scopes every request via X-Workspace-Id and
  // re-fetches the snapshot so the UI shows that domain's data.
  const refreshWorkspaces = useCallback(async () => {
    try {
      const res = await apiClient.listWorkspaces();
      setWorkspacesState(res.workspaces || []);
      setActiveWorkspaceIdState(res.activeWorkspaceId ?? null);
      apiClient.setActiveWorkspaceId(res.activeWorkspaceId ?? null);
    } catch {
      // Keep the current list when the registry is unreachable.
    }
  }, []);

  const switchWorkspace = useCallback(
    async (workspaceId: string | null) => {
      apiClient.setActiveWorkspaceId(workspaceId);
      setActiveWorkspaceIdState(workspaceId);
      // Reset transient navigation/selection so the new domain starts clean.
      setActiveCollectionId(null);
      setActivePairingCollectionId(null);
      setField('maskDeskSeed', null);
      setSelectedIds([]);
      setPromptAttachments([]);
      try {
        const snap = await apiClient.getWorkspace();
        applySnapshot(snap);
      } catch (err) {
        showToast(`切换工作区失败：${err instanceof Error ? err.message : String(err)}`);
      }
    },
    [applySnapshot, showToast]
  );

  const createWorkspace = useCallback(
    async (name: string) => {
      const trimmed = name.trim() || '未命名工作区';
      try {
        const res = await apiClient.createWorkspace(trimmed);
        setWorkspacesState((prev) => [...prev, res.workspace]);
        showToast(`已创建工作区“${trimmed}”`);
        return res.workspace;
      } catch (err) {
        showToast(`创建工作区失败：${err instanceof Error ? err.message : String(err)}`);
        return null;
      }
    },
    [showToast]
  );

  const renameWorkspace = useCallback(
    async (id: string, name: string) => {
      const trimmed = name.trim();
      if (!trimmed) return;
      try {
        const res = await apiClient.patchWorkspace(id, { name: trimmed });
        setWorkspacesState((prev) => prev.map((w) => (w.id === id ? res.workspace : w)));
        // The registry is the source of truth for workspace summaries, so the
        // home page card must show the new name too.
        setWorkspaceSummariesState((prev) =>
          prev.map((s) => (s.id === id ? { ...s, name: trimmed } : s))
        );
        showToast(`工作区已重命名为“${trimmed}”`);
      } catch (err) {
        showToast(`重命名失败：${err instanceof Error ? err.message : String(err)}`);
      }
    },
    [showToast]
  );

  const deleteWorkspace = useCallback(
    async (ids: string | string[]) => {
      const targets = (Array.isArray(ids) ? ids : [ids]).filter(Boolean);
      if (targets.length === 0) return;
      try {
        for (const id of targets) {
          await apiClient.deleteWorkspace(id);
        }
        const removed = new Set(targets);
        setWorkspacesState((prev) => prev.filter((w) => !removed.has(w.id)));
        // The home page card counts come from the per-workspace summaries, so a
        // deleted workspace must be dropped there too or its card lingers.
        setWorkspaceSummariesState((prev) =>
          prev.filter((s) => !removed.has(s.id))
        );
        showToast(
          targets.length === 1 ? '已删除工作区' : `已删除 ${targets.length} 个工作区`
        );
        if (targets.includes(apiClient.getActiveWorkspaceId() ?? '')) {
          // Deleting the workspace we are in returns to the home page rather
          // than silently switching into some other workspace.
          await switchWorkspace(null);
        }
      } catch (err) {
        showToast(`删除工作区失败：${err instanceof Error ? err.message : String(err)}`);
      }
    },
    [showToast, switchWorkspace]
  );

  const toggleWorkspacePin = useCallback(
    async (id: string) => {
      const current = singletonStore?.workspaces.find((w) => w.id === id);
      if (!current) return;
      try {
        const res = await apiClient.patchWorkspace(id, { pinned: !current.pinned });
        setWorkspacesState((prev) => prev.map((w) => (w.id === id ? res.workspace : w)));
      } catch (err) {
        showToast(`置顶失败：${err instanceof Error ? err.message : String(err)}`);
      }
    },
    [showToast]
  );

  const setSidebarOrder = useCallback(
    (next: SidebarNavItemId[] | ((prev: SidebarNavItemId[]) => SidebarNavItemId[])) => {
      setSidebarOrderState((prev) => {
        const resolved = typeof next === 'function' ? next(prev) : next;
        apiClient.patchWorkspacePrefs({ sidebarOrder: resolved }).catch(() => {});
        return resolved;
      });
    },
    []
  );

  const setAppSettings = useCallback((next: AppSettings | ((prev: AppSettings) => AppSettings)) => {
    setAppSettingsState((prev) => {
      const resolved = typeof next === 'function' ? next(prev) : next;
      apiClient.patchWorkspacePrefs({ appSettings: resolved }).catch(() => {});
      return resolved;
    });
  }, []);

  const setPromptSettings = useCallback(
    (next: PromptSettings | ((prev: PromptSettings) => PromptSettings)) => {
      setPromptSettingsState((prev) => {
        const resolved = typeof next === 'function' ? next(prev) : next;
        apiClient.patchWorkspacePrefs({ promptSettings: resolved }).catch(() => {});
        return resolved;
      });
    },
    []
  );

  const setAgentConfig = useCallback((next: AgentConfig | ((prev: AgentConfig) => AgentConfig)) => {
    setAgentConfigState((prev) => {
      const resolved = typeof next === 'function' ? next(prev) : next;
      apiClient.patchWorkspacePrefs({ agentConfig: resolved }).catch(() => {});
      return resolved;
    });
  }, []);

  const syncSelectionAndAttachments = useCallback(
    (nextSelectedIds: string[]) => {
      setSelectedIds(nextSelectedIds);
      const imageIds = nextSelectedIds.filter((id) => {
        const asset = assets.find((a) => a.id === id && !a.trashed);
        return asset && asset.kind === 'image';
      });
      setPromptAttachments(imageIds);
    },
    [assets]
  );

  const clearSelection = useCallback(() => {
    setSelectedIds([]);
    setPromptAttachments([]);
  }, []);

  const getDescendantCollectionIds = useCallback(
    (rootId: string): string[] => {
      const result: string[] = [rootId];
      const queue = [rootId];
      while (queue.length > 0) {
        const curr = queue.shift()!;
        for (const col of collections) {
          if (!col.trashed && col.parentId === curr) {
            result.push(col.id);
            queue.push(col.id);
          }
        }
      }
      return result;
    },
    [collections]
  );

  const getEffectiveCollectionIds = useCallback(
    (rootId: string, includeSources = true): string[] => {
      const colById = new Map(collections.map((c) => [c.id, c]));
      const result: string[] = [];
      const seen = new Set<string>();
      const queue = [rootId];
      while (queue.length > 0) {
        const curr = queue.shift()!;
        if (seen.has(curr)) continue;
        const col = colById.get(curr);
        if (curr !== rootId && (!col || col.trashed)) continue;
        seen.add(curr);
        result.push(curr);
        for (const child of collections) {
          if (!child.trashed && child.parentId === curr && !seen.has(child.id)) {
            queue.push(child.id);
          }
        }
        if (includeSources && col?.sourceCollectionIds?.length) {
          for (const srcId of col.sourceCollectionIds) {
            const srcCol = colById.get(srcId);
            if (srcCol && !srcCol.trashed && !seen.has(srcId)) {
              queue.push(srcId);
            }
          }
        }
      }
      return result;
    },
    [collections]
  );

  const getResolvedCollectionAssets = useCallback(
    (collectionId: string, deduplicateSha256?: boolean): MediaAsset[] => {
      const col = collections.find((c) => c.id === collectionId);
      if (col?.datasetType === 'annotation') {
        return annotationDatasets[collectionId]?.assets ?? [];
      }
      const shouldDedup =
        deduplicateSha256 ?? ((col?.sourceCollectionIds?.length ?? 0) > 0);
      const effIds = getEffectiveCollectionIds(collectionId, true);
      if (effIds.length === 0) return [];
      const priority = new Map<string, number>();
      effIds.forEach((id, idx) => priority.set(id, idx));
      const matched = assets.filter(
        (a) => !a.trashed && a.collectionId && priority.has(a.collectionId)
      );
      matched.sort((a, b) => {
        const pa = priority.get(a.collectionId || '') ?? 999999;
        const pb = priority.get(b.collectionId || '') ?? 999999;
        if (pa !== pb) return pa - pb;
        return a.createdAt - b.createdAt;
      });
      if (!shouldDedup) return matched;
      const out: MediaAsset[] = [];
      const seenShas = new Set<string>();
      for (const a of matched) {
        const sha = (a.sha256 || '').trim();
        if (sha) {
          if (seenShas.has(sha)) continue;
          seenShas.add(sha);
        }
        out.push(a);
      }
      return out;
    },
    [annotationDatasets, assets, collections, getEffectiveCollectionIds]
  );

  const syncCollectionI2IPairs = useCallback(
    (collectionId: string, pairs: PairingPairItem[]) => {
      const nextRows: I2IPairRef[] = pairs
        .filter((p) => !p.isInherited)
        .map((p) => ({
          id: p.id,
          collectionId,
          pairNumber: p.pairNumber,
          pairIndex: p.pairIndex,
          startAssetId: p.startAsset.id,
          endAssetId: p.endAsset.id,
          instruction: p.instruction || '',
          createdAt: p.createdAt,
        }));
      setI2IPairs((prev) => [
        ...prev.filter((r) => r.collectionId !== collectionId),
        ...nextRows,
      ]);
    },
    []
  );

  const getResolvedCollectionPairs = useCallback(
    (collectionId: string): ResolvedI2IPair[] => {
      const colById = new Map(collections.map((c) => [c.id, c]));
      const orderedIds: string[] = [];
      const seenCols = new Set<string>();
      const queue = [collectionId];
      while (queue.length > 0) {
        const curr = queue.shift()!;
        if (seenCols.has(curr)) continue;
        const col = colById.get(curr);
        if (curr !== collectionId && (!col || col.trashed)) continue;
        seenCols.add(curr);
        orderedIds.push(curr);
        if (col?.sourceCollectionIds?.length) {
          for (const srcId of col.sourceCollectionIds) {
            const srcCol = colById.get(srcId);
            if (srcCol && !srcCol.trashed && !seenCols.has(srcId)) {
              queue.push(srcId);
            }
          }
        }
      }
      const priority = new Map<string, number>();
      orderedIds.forEach((id, idx) => priority.set(id, idx));

      const byId = new Map<string, MediaAsset>();
      for (const a of assets) {
        if (!a.trashed && a.kind === 'image') byId.set(a.id, a);
      }

      const relevant = i2iPairs.filter((ref) => priority.has(ref.collectionId));
      relevant.sort((a, b) => {
        const pa = priority.get(a.collectionId) ?? 999999;
        const pb = priority.get(b.collectionId) ?? 999999;
        if (pa !== pb) return pa - pb;
        return a.pairIndex - b.pairIndex;
      });

      const out: ResolvedI2IPair[] = [];
      const seenIdPairs = new Set<string>();
      const seenShaPairs = new Set<string>();
      const rootCol = colById.get(collectionId);
      const hasI2iSource = (rootCol?.sourceCollectionIds || []).some(
        (srcId) => colById.get(srcId)?.datasetType === 'i2i'
      );
      const isMerged =
        orderedIds.length > 1 && (rootCol?.datasetType !== 'i2i' || hasI2iSource);
      for (const ref of relevant) {
        const startAsset = byId.get(ref.startAssetId);
        const endAsset = byId.get(ref.endAssetId);
        if (!startAsset || !endAsset) continue;
        const idKey = `${startAsset.id}::${endAsset.id}`;
        const sSha = (startAsset.sha256 || '').trim();
        const eSha = (endAsset.sha256 || '').trim();
        const shaKey = sSha && eSha ? `${sSha}::${eSha}` : '';
        if (isMerged) {
          if (seenIdPairs.has(idKey)) continue;
          if (shaKey && seenShaPairs.has(shaKey)) continue;
          seenIdPairs.add(idKey);
          if (shaKey) seenShaPairs.add(shaKey);
        }
        const displayIdx = out.length + 1;
        const isInherited = ref.collectionId !== collectionId;
        out.push({
          id: ref.id,
          pairNumber: isMerged ? String(displayIdx).padStart(4, '0') : ref.pairNumber,
          pairIndex: isMerged ? displayIdx : ref.pairIndex,
          startAsset,
          endAsset,
          instruction: ref.instruction || '',
          sourceCollectionId: ref.collectionId,
          sourceCollectionName: colById.get(ref.collectionId)?.name || '',
          isInherited,
        });
      }
      return out;
    },
    [assets, collections, i2iPairs]
  );

  const getCollectionAssetCount = useCallback(
    (collectionId: string): number => {
      const col = collections.find((c) => c.id === collectionId);
      if (col?.datasetType === 'annotation') {
        return (
          annotationDatasets[collectionId]?.assetCount ??
          annotationSummaries[collectionId]?.assetCount ??
          0
        );
      }
      if (col?.datasetType === 'i2i') {
        const pairCount = getResolvedCollectionPairs(collectionId).length;
        if (pairCount > 0 || (col.sourceCollectionIds?.length ?? 0) > 0) return pairCount;
      }
      return getResolvedCollectionAssets(collectionId).length;
    },
    [
      annotationDatasets,
      annotationSummaries,
      collections,
      getResolvedCollectionAssets,
      getResolvedCollectionPairs,
    ]
  );

  const getCollectionCoverUrl = useCallback(
    (collectionId: string): string | undefined => {
      const col = collections.find((c) => c.id === collectionId);
      if (col?.datasetType === 'annotation') {
        const annotationAssets = annotationDatasets[collectionId]?.assets ?? [];
        return annotationAssets.find((a) => a.thumbnailUrl)?.thumbnailUrl || undefined;
      }
      if (col?.datasetType === 'i2i') {
        const pairs = getResolvedCollectionPairs(collectionId);
        if (pairs.length > 0) {
          return pairs[0].endAsset.thumbnailUrl || pairs[0].startAsset.thumbnailUrl;
        }
      }
      const resolved = getResolvedCollectionAssets(collectionId);
      return resolved[0]?.thumbnailUrl;
    },
    [
      annotationDatasets,
      collections,
      getResolvedCollectionAssets,
      getResolvedCollectionPairs,
    ]
  );

  // Restore a recorded position without pushing it back onto the stack.
  const applyNavPosition = useCallback(
    (pos: NavPosition) => {
      setField('activeWorkspaceId', pos.activeWorkspaceId);
      setField('editingAssetId', pos.editingAssetId);
      setField('editorSubMode', pos.editorSubMode);
      setField('activePairingCollectionId', pos.activePairingCollectionId);
      setField('activeCollectionId', pos.activeCollectionId);
      setField('selectedIds', []);
      setField('route', pos.route);
      if (pos.route === 'collection' && pos.activeCollectionId) {
        const col = collections.find((c) => c.id === pos.activeCollectionId);
        if (col?.datasetType === 'annotation') {
          void loadAnnotationDataset(pos.activeCollectionId);
        }
      }
    },
    [S, collections, loadAnnotationDataset]
  );

  const openCollection = useCallback(
    (collectionId: string) => {
      setActiveCollectionId(collectionId);
      setRoute('collection');
      clearSelection();
      const col = collections.find((c) => c.id === collectionId);
      if (col?.datasetType === 'annotation') {
        void loadAnnotationDataset(collectionId);
      }
    },
    [clearSelection, collections, loadAnnotationDataset]
  );

  const openLibraryRoot = useCallback(() => {
    setActiveCollectionId(null);
    setRoute('library');
    clearSelection();
  }, [clearSelection]);

  const openMaskDesk = useCallback(
    (seed?: { collectionId?: string | null; assetIds?: string[] }) => {
      maskDeskSeedSeq += 1;
      if (seed && (seed.collectionId || (seed.assetIds && seed.assetIds.length > 0))) {
        setField('maskDeskSeed', {
          nonce: Date.now() + maskDeskSeedSeq,
          collectionId: seed.collectionId ?? null,
          assetIds: seed.assetIds ? [...seed.assetIds] : undefined,
        });
      } else {
        setField('maskDeskSeed', null);
      }
      setRoute('mask');
    },
    [setRoute]
  );

  // 返回上一页 walks the recorded history: it restores the previous POSITION
  // (route + collection + editor + workspace), which is what a browser back
  // button does. Falling back to level-based navigation only happens when the
  // stack is empty (e.g. right after a refresh).
  const navigateBack = useCallback(() => {
    const history = S.navHistory;
    if (history.length > 1) {
      let targetIndex = history.length - 2;
      if (route === 'edit') {
        // Browsing images inside the viewer pushes edit positions; back exits
        // the viewer to the page before browsing instead of walking images.
        while (targetIndex > 0 && history[targetIndex].route === 'edit') {
          targetIndex -= 1;
        }
        if (history[targetIndex].route === 'edit') {
          setField('navHistory', []);
          setRoute('library');
          setActiveCollectionId(null);
          return;
        }
      }
      const nextHistory = history.slice(0, targetIndex + 1);
      const target = nextHistory[nextHistory.length - 1];
      setField('navHistory', nextHistory);
      applyNavPosition(target);
      return;
    }
    if (route === 'home') {
      // Nothing behind us: refresh the workspace data shown there.
      void refreshWorkspace();
      return;
    }
    if (route === 'collection' && activeCollectionId) {
      const current = collections.find((c) => c.id === activeCollectionId);
      if (current?.parentId) {
        setActiveCollectionId(current.parentId);
      } else {
        setActiveCollectionId(null);
        setRoute('library');
      }
      clearSelection();
      return;
    }
    setRoute('library');
    setActiveCollectionId(null);
  }, [S, route, activeCollectionId, collections, clearSelection]);

  /** Whether 返回上一页 has somewhere to go. */
  const canNavigateBack = useCallback(() => S.navHistory.length > 1, [S]);

  /** True navigation history, exposed for tests and the header. */
  const navHistory = S.navHistory;

  const openAssetEditor = useCallback((assetId: string, mode: EditorSubMode = 'view') => {
    setEditingAssetId(assetId);
    setEditorSubMode(mode);
    setRoute('edit');
  }, []);

  // Mutations backed by FastAPI
  const toggleFavoriteAsset = useCallback(
    (assetId: string) => {
      const cur = assets.find((a) => a.id === assetId);
      if (!cur) return;
      const nextFav = !cur.favorite;
      setAssets((prev) => prev.map((a) => (a.id === assetId ? { ...a, favorite: nextFav } : a)));
      apiClient
        .patchAsset(assetId, { favorite: nextFav })
        .then((upd) => {
          setAssets((prev) => upsertById(prev, upd));
          showToast(nextFav ? `已收藏“${upd.title}”` : `已取消收藏“${upd.title}”`);
        })
        .catch((err) => showToast(`更新收藏失败：${err.message}`));
    },
    [assets, showToast]
  );

  const toggleFavoriteCollection = useCallback(
    (collectionId: string) => {
      const cur = collections.find((c) => c.id === collectionId);
      if (!cur) return;
      const nextFav = !cur.favorite;
      setCollections((prev) =>
        prev.map((c) => (c.id === collectionId ? { ...c, favorite: nextFav } : c))
      );
      apiClient
        .patchCollection(collectionId, { favorite: nextFav })
        .then((upd) => {
          setCollections((prev) => upsertById(prev, upd));
          showToast(nextFav ? `已收藏集合“${upd.name}”` : `已取消收藏集合“${upd.name}”`);
        })
        .catch((err) => showToast(`更新集合收藏失败：${err.message}`));
    },
    [collections, showToast]
  );

  const renameAsset = useCallback(
    (assetId: string, newTitle: string) => {
      const trimmed = newTitle.trim();
      if (!trimmed) return;
      setAssets((prev) => prev.map((a) => (a.id === assetId ? { ...a, title: trimmed } : a)));
      apiClient
        .patchAsset(assetId, { title: trimmed })
        .then((upd) => {
          setAssets((prev) => upsertById(prev, upd));
          showToast(`已重命名为“${upd.title}”`);
        })
        .catch((err) => showToast(`重命名失败：${err.message}`));
    },
    [showToast]
  );

  const renameCollection = useCallback(
    (collectionId: string, newName: string) => {
      const trimmed = newName.trim();
      if (!trimmed) return;
      setCollections((prev) => prev.map((c) => (c.id === collectionId ? { ...c, name: trimmed } : c)));
      apiClient
        .patchCollection(collectionId, { name: trimmed })
        .then((upd) => {
          setCollections((prev) => upsertById(prev, upd));
          showToast(`集合已重命名为“${upd.name}”`);
        })
        .catch((err) => showToast(`重命名集合失败：${err.message}`));
    },
    [showToast]
  );

  const duplicateAssets = useCallback(
    async (ids: string[]) => {
      if (ids.length === 0) return;
      try {
        const copies = await Promise.all(ids.map((id) => apiClient.duplicateAsset(id)));
        setAssets((prev) => {
          let next = prev;
          copies.forEach((c) => {
            next = upsertById(next, c, true);
          });
          return next;
        });
        showToast(copies.length === 1 ? `已复制“${copies[0].title}”` : `已复制 ${copies.length} 项内容`);
      } catch (err) {
        showToast(`复制失败：${err instanceof Error ? err.message : String(err)}`);
      }
    },
    [showToast]
  );

  const duplicateAsset = useCallback(
    (assetId: string) => {
      duplicateAssets([assetId]);
    },
    [duplicateAssets]
  );

  const moveAssetsToCollection = useCallback(
    (assetIds: string[], targetCollectionId: string | null) => {
      if (assetIds.length === 0) return;
      if (targetCollectionId) {
        const targetCol = collections.find((c) => c.id === targetCollectionId);
        if (targetCol?.datasetType === 'i2i') {
          showToast(I2I_SINGLE_ASSET_ERROR);
          return;
        }
      }
      const prevMap = new Map<string, string | null>();
      assets.forEach((a) => {
        if (assetIds.includes(a.id)) prevMap.set(a.id, a.collectionId);
      });
      apiClient
        .moveAssets(assetIds, targetCollectionId)
        .then(({ assets: updated }) => {
          setAssets((prev) => {
            let next = prev;
            updated.forEach((u) => {
              next = upsertById(next, u);
            });
            return next;
          });
          const targetName =
            targetCollectionId === null
              ? '根目录库'
              : collections.find((c) => c.id === targetCollectionId)?.name || '集合';
          showToast(`已将 ${assetIds.length} 项移动到“${targetName}”`, () => {
            prevMap.forEach((colId, aid) => {
              apiClient.moveAssets([aid], colId).catch(() => {});
            });
          });
        })
        .catch((err) => showToast(`移动失败：${err.message}`));
    },
    [assets, collections, showToast]
  );

  const moveCollectionsToParent = useCallback(
    async (collectionIds: string[], targetParentId: string | null) => {
      if (collectionIds.length === 0) return;
      const prevMap = new Map<string, string | null>();
      const validIds: string[] = [];
      for (const colId of collectionIds) {
        const col = collections.find((c) => c.id === colId && !c.trashed);
        if (!col) continue;
        if (colId === targetParentId) continue;
        if (targetParentId !== null) {
          const descendants = getDescendantCollectionIds(colId);
          if (descendants.includes(targetParentId)) continue;
        }
        if (col.parentId === targetParentId) continue;
        prevMap.set(colId, col.parentId);
        validIds.push(colId);
      }
      if (validIds.length === 0) return;
      try {
        const updated = await Promise.all(
          validIds.map((id) => apiClient.patchCollection(id, { parentId: targetParentId }))
        );
        setCollections((prev) => {
          let next = prev;
          updated.forEach((u) => {
            next = upsertById(next, u);
          });
          return next;
        });
        clearSelection();
        const targetName =
          targetParentId === null
            ? '根目录库'
            : collections.find((c) => c.id === targetParentId)?.name || '集合';
        showToast(`已将 ${updated.length} 个集合移动到“${targetName}”`, () => {
          prevMap.forEach((oldParentId, cid) => {
            apiClient.patchCollection(cid, { parentId: oldParentId }).catch(() => {});
          });
        });
      } catch (err) {
        showToast(`移动集合失败：${err instanceof Error ? err.message : String(err)}`);
      }
    },
    [clearSelection, collections, getDescendantCollectionIds, showToast]
  );

  const duplicateCollections = useCallback(
    async (
      collectionIds: string[],
      targetParentId?: string | null
    ): Promise<CollectionItem[]> => {
      const seen = new Set<string>();
      const validIds = collectionIds.filter((id) => {
        if (seen.has(id)) return false;
        seen.add(id);
        return collections.some((c) => c.id === id && !c.trashed);
      });
      if (validIds.length === 0) return [];
      try {
        const results = await Promise.all(
          validIds.map((id) =>
            apiClient.duplicateCollection(
              id,
              targetParentId === undefined ? {} : { parentId: targetParentId }
            )
          )
        );
        const createdCollections = results.flatMap((res) => res.collections || []);
        const createdAssets = results.flatMap((res) => res.assets || []);
        const createdPairs = results.flatMap((res) => res.pairs || []);
        const rootCopies = results
          .map((res) => res.collection)
          .filter(Boolean) as CollectionItem[];
        if (createdCollections.length > 0) {
          setCollections((prev) => {
            let next = prev;
            createdCollections.forEach((col) => {
              next = upsertById(next, col, true);
            });
            return next;
          });
        }
        if (createdAssets.length > 0) {
          setAssets((prev) => {
            let next = prev;
            createdAssets.forEach((asset) => {
              next = upsertById(next, asset, true);
            });
            return next;
          });
        }
        if (createdPairs.length > 0) {
          setI2IPairs((prev) => {
            const nextIds = new Set(createdPairs.map((pair) => pair.id));
            return [...prev.filter((pair) => !nextIds.has(pair.id)), ...createdPairs];
          });
        }
        if (createdCollections.some((col) => col.datasetType === 'annotation')) {
          void loadAnnotationSummaries();
        }
        if (rootCopies.length === 1) {
          showToast(`已复制集合“${rootCopies[0].name}”`);
        } else {
          showToast(`已复制 ${rootCopies.length} 个集合`);
        }
        return rootCopies;
      } catch (err) {
        showToast(`复制集合失败：${err instanceof Error ? err.message : String(err)}`);
        return [];
      }
    },
    [collections, loadAnnotationSummaries, showToast]
  );

  const copyAssetsToCollection = useCallback(
    async (assetIds: string[], targetCollectionId: string | null) => {
      if (assetIds.length === 0) return;
      if (targetCollectionId) {
        const targetCol = collections.find((c) => c.id === targetCollectionId);
        if (targetCol?.datasetType === 'i2i') {
          showToast(I2I_SINGLE_ASSET_ERROR);
          return;
        }
      }
      try {
        const { assets: created, skipped } = await apiClient.copyAssets(
          assetIds,
          targetCollectionId
        );
        if (created.length > 0) {
          setAssets((prev) => {
            let next = prev;
            created.forEach((u) => {
              next = upsertById(next, u, true);
            });
            return next;
          });
        }
        const targetName =
          targetCollectionId === null
            ? '根目录库'
            : collections.find((c) => c.id === targetCollectionId)?.name || '集合';
        if (created.length === 0 && skipped > 0) {
          showToast(`目标“${targetName}”已包含全部 ${skipped} 张相同图像`);
        } else if (skipped > 0) {
          showToast(
            `已复制 ${created.length} 项到“${targetName}”（跳过 ${skipped} 项重复）`
          );
        } else {
          showToast(`已复制 ${created.length} 项到“${targetName}”`);
        }
      } catch (err) {
        showToast(`复制失败：${err instanceof Error ? err.message : String(err)}`);
      }
    },
    [collections, showToast]
  );

  const transferCollectionAssets = useCallback(
    async (
      sourceCollectionId: string,
      targetCollectionId: string | null,
      mode: 'copy' | 'move'
    ) => {
      if (targetCollectionId) {
        const targetCol = collections.find((c) => c.id === targetCollectionId);
        if (targetCol?.datasetType === 'i2i') {
          showToast(I2I_SINGLE_ASSET_ERROR);
          return;
        }
      }
      const srcName =
        collections.find((c) => c.id === sourceCollectionId)?.name || '源集合';
      const targetName =
        targetCollectionId === null
          ? '根目录库'
          : collections.find((c) => c.id === targetCollectionId)?.name || '目标集合';
      const prevMap = new Map<string, string | null>();
      if (mode === 'move') {
        const srcIds = new Set(getDescendantCollectionIds(sourceCollectionId));
        assets.forEach((a) => {
          if (!a.trashed && a.collectionId && srcIds.has(a.collectionId)) {
            prevMap.set(a.id, a.collectionId);
          }
        });
      }
      try {
        const res = await apiClient.transferCollectionAssets(sourceCollectionId, {
          targetCollectionId,
          mode,
          includeSubcollections: true,
        });
        if (res.assets.length > 0) {
          setAssets((prev) => {
            let next = prev;
            res.assets.forEach((u) => {
              next = upsertById(next, u, mode === 'copy');
            });
            return next;
          });
        }
        if (mode === 'move') {
          if (res.assets.length === 0) {
            showToast(`“${srcName}”暂无可移动的图像`);
          } else {
            showToast(`已将“${srcName}”的 ${res.assets.length} 项移动到“${targetName}”`, () => {
              prevMap.forEach((colId, aid) => {
                apiClient.moveAssets([aid], colId).catch(() => {});
              });
            });
          }
        } else if (res.assets.length === 0 && res.skipped > 0) {
          showToast(`“${targetName}”已包含“${srcName}”的全部 ${res.skipped} 项图像`);
        } else if (res.assets.length === 0) {
          showToast(`“${srcName}”暂无可复制的图像`);
        } else if (res.skipped > 0) {
          showToast(
            `已将“${srcName}”的 ${res.assets.length} 项复制到“${targetName}”（跳过 ${res.skipped} 项重复）`
          );
        } else {
          showToast(`已将“${srcName}”的 ${res.assets.length} 项复制到“${targetName}”`);
        }
      } catch (err) {
        showToast(`操作失败：${err instanceof Error ? err.message : String(err)}`);
      }
    },
    [assets, collections, getDescendantCollectionIds, showToast]
  );

  const trashAssets = useCallback(
    (assetIds: string[]) => {
      if (assetIds.length === 0) return;
      apiClient
        .trashAssets(assetIds)
        .then(({ assets: updated }) => {
          setAssets((prev) => {
            let next = prev;
            updated.forEach((u) => {
              next = upsertById(next, u);
            });
            return next;
          });
          setSelectedIds((prev) => prev.filter((id) => !assetIds.includes(id)));
          setPromptAttachments((prev) => prev.filter((id) => !assetIds.includes(id)));
          if (editingAssetId && assetIds.includes(editingAssetId)) {
            setEditingAssetId(null);
            setRoute('library');
          }
          showToast(`已将 ${assetIds.length} 项移至归档`, () => {
            apiClient
              .restoreAssets(assetIds)
              .then(({ assets: restored }) =>
                setAssets((prev) => {
                  let next = prev;
                  restored.forEach((u) => {
                    next = upsertById(next, u);
                  });
                  return next;
                })
              )
              .catch(() => {});
          });
        })
        .catch((err) => showToast(`移至归档失败：${err.message}`));
    },
    [editingAssetId, showToast]
  );

  const trashCollection = useCallback(
    (collectionId: string) => {
      apiClient
        .deleteCollection(collectionId)
        .then(({ trashedIds, trashedAssetIds = [], trashedAt }) => {
          const trashedSet = new Set(trashedIds);
          const trashedAssetSet = new Set(trashedAssetIds);
          setCollections((prev) =>
            prev.map((c) => (trashedSet.has(c.id) ? { ...c, trashed: true } : c))
          );
          if (trashedAssetSet.size > 0) {
            const nowMs = trashedAt ?? Date.now();
            setAssets((prev) =>
              prev.map((a) =>
                trashedAssetSet.has(a.id) ? { ...a, trashed: true, trashedAt: nowMs } : a
              )
            );
          }
          if (activeCollectionId && trashedSet.has(activeCollectionId)) {
            setActiveCollectionId(null);
            setRoute('library');
            setSelectedIds([]);
            setPromptAttachments([]);
          } else {
            setSelectedIds((prev) =>
              prev.filter((id) => !trashedSet.has(id) && !trashedAssetSet.has(id))
            );
            setPromptAttachments((prev) => prev.filter((id) => !trashedAssetSet.has(id)));
          }
          showToast(
            trashedAssetIds.length > 0
              ? `已将集合及 ${trashedAssetIds.length} 项内容移入归档`
              : '已将集合移入归档'
          );
        })
        .catch((err) => showToast(`删除集合失败：${err.message}`));
    },
    [activeCollectionId, showToast]
  );

  const restoreCollection = useCallback(
    (collectionId: string) => {
      apiClient
        .restoreCollection(collectionId)
        .then(({ restoredCollectionIds, restoredAssetIds }) => {
          const colSet = new Set(restoredCollectionIds);
          const assetSet = new Set(restoredAssetIds);
          setCollections((prev) =>
            prev.map((c) => (colSet.has(c.id) ? { ...c, trashed: false } : c))
          );
          if (assetSet.size > 0) {
            setAssets((prev) =>
              prev.map((a) =>
                assetSet.has(a.id) ? { ...a, trashed: false, trashedAt: undefined } : a
              )
            );
          }
          showToast(
            restoredAssetIds.length > 0
              ? `已恢复集合及 ${restoredAssetIds.length} 项内容`
              : '已恢复集合'
          );
        })
        .catch((err) => showToast(`恢复集合失败：${err.message}`));
    },
    [showToast]
  );

  const restoreAssets = useCallback(
    (assetIds: string[]) => {
      apiClient
        .restoreAssets(assetIds)
        .then(({ assets: restored, restoredCollectionIds = [] }) => {
          setAssets((prev) => {
            let next = prev;
            restored.forEach((u) => {
              next = upsertById(next, u);
            });
            return next;
          });
          if (restoredCollectionIds.length > 0) {
            const colSet = new Set(restoredCollectionIds);
            setCollections((prev) =>
              prev.map((c) => (colSet.has(c.id) ? { ...c, trashed: false } : c))
            );
          }
          showToast(`已恢复 ${assetIds.length} 项内容`);
        })
        .catch((err) => showToast(`恢复失败：${err.message}`));
    },
    [showToast]
  );

  const restoreFromArchive = useCallback(
    (ids: { assets: string[]; collections: string[] }) => {
      if (ids.assets.length === 0 && ids.collections.length === 0) return;
      let pending = 0;
      let failed = false;
      const finish = () => {
        pending -= 1;
        if (pending > 0) return;
        if (failed) {
          showToast('部分恢复失败');
          return;
        }
        const total = ids.assets.length + ids.collections.length;
        showToast(`已恢复 ${total} 项内容`);
      };
      ids.collections.forEach((colId) => {
        pending += 1;
        apiClient
          .restoreCollection(colId)
          .then(({ restoredCollectionIds, restoredAssetIds }) => {
            const colSet = new Set(restoredCollectionIds);
            const assetSet = new Set(restoredAssetIds);
            setCollections((prev) =>
              prev.map((c) => (colSet.has(c.id) ? { ...c, trashed: false } : c))
            );
            if (assetSet.size > 0) {
              setAssets((prev) =>
                prev.map((a) =>
                  assetSet.has(a.id) ? { ...a, trashed: false, trashedAt: undefined } : a
                )
              );
            }
          })
          .catch(() => {
            failed = true;
          })
          .finally(finish);
      });
      if (ids.assets.length > 0) {
        pending += 1;
        apiClient
          .restoreAssets(ids.assets)
          .then(({ assets: restored, restoredCollectionIds = [] }) => {
            setAssets((prev) => {
              let next = prev;
              restored.forEach((u) => {
                next = upsertById(next, u);
              });
              return next;
            });
            if (restoredCollectionIds.length > 0) {
              const colSet = new Set(restoredCollectionIds);
              setCollections((prev) =>
                prev.map((c) => (colSet.has(c.id) ? { ...c, trashed: false } : c))
              );
            }
          })
          .catch(() => {
            failed = true;
          })
          .finally(finish);
      }
    },
    [showToast]
  );

  const deleteFromArchive = useCallback(
    (ids: { assets: string[]; collections: string[] }) => {
      if (ids.assets.length === 0 && ids.collections.length === 0) return;
      apiClient
        .permanentDelete({ assetIds: ids.assets, collectionIds: ids.collections })
        .then(({ deletedIds, deletedCollectionIds }) => {
          const delSet = new Set(deletedIds);
          const delColSet = new Set(deletedCollectionIds);
          setAssets((prev) => prev.filter((a) => !delSet.has(a.id)));
          setCollections((prev) => prev.filter((c) => !delColSet.has(c.id)));
          const total = deletedIds.length + deletedCollectionIds.length;
          showToast(`已永久删除 ${total} 项归档内容`);
        })
        .catch((err) => showToast(`删除失败：${err.message}`));
    },
    [showToast]
  );

  const restoreAllTrash = useCallback(() => {
    apiClient
      .restoreAllTrash()
      .then(({ assets: all, collections: allCols }) => {
        setAssets(all);
        if (allCols) {
          setCollections(allCols);
        } else {
          setCollections((prev) => prev.map((c) => ({ ...c, trashed: false })));
        }
        showToast('已恢复归档中的所有内容');
      })
      .catch((err) => showToast(`恢复失败：${err.message}`));
  }, [showToast]);

  const emptyTrash = useCallback(() => {
    apiClient
      .emptyTrash()
      .then(({ deletedIds, deletedCollectionIds = [] }) => {
        const delSet = new Set(deletedIds);
        const delColSet = new Set(deletedCollectionIds);
        setAssets((prev) => prev.filter((a) => !delSet.has(a.id)));
        if (delColSet.size > 0) {
          setCollections((prev) => prev.filter((c) => !delColSet.has(c.id)));
        }
        showToast('已清空归档');
      })
      .catch((err) => showToast(`清空失败：${err.message}`));
  }, [showToast]);

  const createCollection = useCallback(
    async (
      name = '未命名的集合',
      parentId: string | null = activeCollectionId,
      datasetType: DatasetType = 'normal',
      sourceCollectionIds?: string[]
    ) => {
      try {
        const created = await apiClient.createCollection(
          name,
          parentId,
          datasetType,
          sourceCollectionIds
        );
        setCollections((prev) => upsertById(prev, created, true));
        const meta = getDatasetTypeMeta(datasetType);
        const mergeSuffix =
          created.sourceCollectionIds && created.sourceCollectionIds.length > 0
            ? `（已关联 ${created.sourceCollectionIds.length} 个子数据集）`
            : '';
        showToast(
          datasetType === 'normal'
            ? `已创建集合“${created.name}”${mergeSuffix}`
            : `已创建 ${meta.label}“${created.name}”${mergeSuffix}`
        );
        return created;
      } catch (err) {
        showToast(`创建集合失败：${err instanceof Error ? err.message : String(err)}`);
        return null;
      }
    },
    [activeCollectionId, showToast]
  );

  const openPairing = useCallback(
    (collectionId?: string | null) => {
      const i2iCols = collections.filter((c) => !c.trashed && c.datasetType === 'i2i');
      let targetId: string | null = null;
      if (collectionId && collections.some((c) => !c.trashed && c.id === collectionId)) {
        targetId = collectionId;
      } else if (
        activePairingCollectionId &&
        i2iCols.some((c) => c.id === activePairingCollectionId)
      ) {
        targetId = activePairingCollectionId;
      } else if (i2iCols.length > 0) {
        targetId = i2iCols[0].id;
      }
      if (targetId) setActivePairingCollectionId(targetId);
      setRoute('pairing');
    },
    [collections, activePairingCollectionId]
  );

  const createPairingProject = useCallback(
    async (name = '新建 I2I 配对') => {
      const created = await createCollection(name, null, 'i2i');
      if (created) {
        setActivePairingCollectionId(created.id);
        setRoute('pairing');
      }
      return created;
    },
    [createCollection]
  );

  const resolveOrCreatePairingTarget = useCallback(
    async (excludeCollectionId?: string, suggestedName?: string): Promise<CollectionItem | null> => {
      const activeTarget = collections.find(
        (c) =>
          !c.trashed &&
          c.datasetType === 'i2i' &&
          c.id === activePairingCollectionId &&
          c.id !== excludeCollectionId
      );
      if (activeTarget) return activeTarget;
      const firstOther = collections.find(
        (c) => !c.trashed && c.datasetType === 'i2i' && c.id !== excludeCollectionId
      );
      if (firstOther) return firstOther;
      return createCollection(suggestedName || '新建 I2I 配对', null, 'i2i');
    },
    [collections, activePairingCollectionId, createCollection]
  );

  const sendCollectionToPairing = useCallback(
    async (sourceCollectionId: string, side: PairingSide) => {
      const srcCol = collections.find((c) => c.id === sourceCollectionId && !c.trashed);
      if (!srcCol) return;
      try {
        const target = await resolveOrCreatePairingTarget(
          sourceCollectionId,
          `${srcCol.name}_i2i`
        );
        if (!target) return;
        const st = await apiClient.addPairingPoolFromCollection(
          target.id,
          side,
          sourceCollectionId
        );
        setActivePairingCollectionId(target.id);
        setRoute('pairing');
        setPairingRefreshTick((t) => t + 1);
        const poolSummary =
          side === 'start'
            ? `当前可配 ${st.counts.startUnpaired} 张`
            : `当前可复用 ${st.counts.endAvailable} 张（已用 ${st.counts.endUsed} 张）`;
        showToast(
          `已将“${srcCol.name}”装入“${target.name}”的 ${
            side === 'start' ? 'Start 原图池' : 'End 目标池'
          }（${poolSummary}）`
        );
      } catch (err) {
        showToast(`装入配对池失败：${err instanceof Error ? err.message : String(err)}`);
      }
    },
    [collections, resolveOrCreatePairingTarget, showToast]
  );

  const sendAssetsToPairing = useCallback(
    async (assetIds: string[], side: PairingSide) => {
      const imgIds = assetIds.filter((id) =>
        assets.some((a) => a.id === id && !a.trashed && a.kind === 'image')
      );
      if (imgIds.length === 0) {
        showToast('请选择至少一张图片发送到图像配对');
        return;
      }
      try {
        const target = await resolveOrCreatePairingTarget();
        if (!target) return;
        await apiClient.addPairingPoolAssets(target.id, side, imgIds);
        setActivePairingCollectionId(target.id);
        setRoute('pairing');
        setPairingRefreshTick((t) => t + 1);
        showToast(
          `已发送 ${imgIds.length} 张图片到“${target.name}”的 ${side === 'start' ? 'Start 原图池' : 'End 目标池'}`
        );
      } catch (err) {
        showToast(`发送失败：${err instanceof Error ? err.message : String(err)}`);
      }
    },
    [assets, resolveOrCreatePairingTarget, showToast]
  );

  const pastePairingPairs = useCallback(
    async (
      collectionId: string,
      pairs: Array<{
        startAssetId: string;
        endAssetId: string;
        instruction: string;
      }>
    ) => {
      try {
        const res = await apiClient.pastePairingPairs(collectionId, pairs);
        if (res.createdAssets.length > 0) {
          setAssets((prev) => {
            let next = prev;
            res.createdAssets.forEach((asset) => {
              next = upsertById(next, asset, true);
            });
            return next;
          });
        }
        if (Array.isArray(res.pairRefs)) {
          setI2IPairs((prev) => [
            ...prev.filter((r) => r.collectionId !== collectionId),
            ...res.pairRefs,
          ]);
        }
        setPairingRefreshTick((t) => t + 1);
        if (res.failures.length > 0) {
          const first = res.failures[0]?.message || '部分配对失败';
          showToast(
            res.created > 0
              ? `已粘贴 ${res.created} 对（跳过 ${res.skipped}，失败 ${res.failures.length}：${first}）`
              : `粘贴配对失败：${first}`
          );
        } else if (res.created === 0 && res.skipped > 0) {
          showToast(`目标集合已包含这 ${res.skipped} 对配对`);
        } else if (res.skipped > 0) {
          showToast(`已粘贴 ${res.created} 对（跳过 ${res.skipped} 对重复）`);
        } else {
          showToast(`已粘贴 ${res.created} 对配对`);
        }
        return res;
      } catch (err) {
        showToast(`粘贴配对失败：${err instanceof Error ? err.message : String(err)}`);
        return null;
      }
    },
    [showToast]
  );

  const appendUploadedAssets = useCallback((uploaded: MediaAsset[]) => {
    if (!uploaded.length) return;
    setAssets((prev) => {
      let next = prev;
      uploaded.forEach((u) => {
        next = upsertById(next, u, true);
      });
      return next;
    });
  }, []);

  const createCollectionFromSelection = useCallback(
    async (ids: string[], name = '未命名的集合') => {
      if (ids.length === 0) return null;
      try {
        const { collection, assets: moved } = await apiClient.createCollectionFromSelection(
          ids,
          name,
          activeCollectionId
        );
        setCollections((prev) => upsertById(prev, collection, true));
        setAssets((prev) => {
          let next = prev;
          moved.forEach((m) => {
            next = upsertById(next, m);
          });
          return next;
        });
        clearSelection();
        showToast(`已用 ${ids.length} 项内容创建集合“${collection.name}”`);
        return collection;
      } catch (err) {
        showToast(`创建集合失败：${err instanceof Error ? err.message : String(err)}`);
        return null;
      }
    },
    [activeCollectionId, clearSelection, showToast]
  );

  const toggleCollectionExpanded = useCallback((collectionId: string) => {
    setCollections((prev) => {
      const target = prev.find((c) => c.id === collectionId);
      if (!target) return prev;
      const nextExpanded = !target.expanded;
      apiClient.patchCollection(collectionId, { expanded: nextExpanded }).catch(() => {});
      return prev.map((c) => (c.id === collectionId ? { ...c, expanded: nextExpanded } : c));
    });
  }, []);

  const addUploadedFiles = useCallback(
    async (files: FileList | File[]) => {
      const targetCol = route === 'collection' ? activeCollectionId : null;
      if (targetCol) {
        const targetColObj = collections.find((c) => c.id === targetCol);
        if (targetColObj?.datasetType === 'i2i') {
          showToast(I2I_SINGLE_ASSET_ERROR);
          return;
        }
      }
      try {
        const { assets: uploaded } = await apiClient.uploadAssets(files, targetCol);
        setAssets((prev) => {
          let next = prev;
          uploaded.forEach((u) => {
            next = upsertById(next, u, true);
          });
          return next;
        });
      } catch (err) {
        showToast(`上传失败：${err instanceof Error ? err.message : String(err)}`);
      }
    },
    [route, activeCollectionId, collections, showToast]
  );

  const submitPrompt = useCallback(
    async (overrideText?: string, overrideMode?: 'image' | 'video') => {
      if (route === 'collection' && activeCollectionId) {
        const targetCol = collections.find((c) => c.id === activeCollectionId);
        if (targetCol?.datasetType === 'i2i') {
          showToast(I2I_SINGLE_ASSET_ERROR);
          return;
        }
      }
      const text = (overrideText ?? promptText).trim();
      if (!text && promptAttachments.length === 0 && !startFrameId) {
        showToast('请输入提示词或添加参考素材');
        return;
      }
      const mode = overrideMode ?? promptSettings.mode;
      const modelName =
        mode === 'image'
          ? promptSettings.imageModel === 'flux-dev'
            ? 'Flux.1 Dev'
            : 'SDXL 1.0'
          : 'Wan 2.1';

      if (appSettings.clearPromptOnSubmit) {
        setPromptText('');
      }
      if (route !== 'library' && route !== 'collection') {
        setRoute(activeCollectionId ? 'collection' : 'library');
      }

      try {
        const { assets: created } = await apiClient.generateAssets({
          prompt: text || '基于参考素材生成',
          mode,
          aspectRatio: promptSettings.aspectRatio,
          model: modelName,
          resolution:
            mode === 'image' ? promptSettings.imageResolution : promptSettings.videoResolution,
          thinkingLevel: promptSettings.thinkingLevel,
          count: promptSettings.count,
          collectionId: route === 'collection' ? activeCollectionId : null,
          ingredientIds: [...promptAttachments],
        });
        setAssets((prev) => {
          let next = prev;
          created.forEach((c) => {
            next = upsertById(next, c, true);
          });
          return next;
        });
      } catch (err) {
        showToast(`生成失败：${err instanceof Error ? err.message : String(err)}`);
      }
    },
    [
      promptText,
      promptAttachments,
      startFrameId,
      promptSettings,
      appSettings.clearPromptOnSubmit,
      route,
      activeCollectionId,
      collections,
      showToast,
    ]
  );

  const reusePromptFromAsset = useCallback(
    (asset: MediaAsset) => {
      if (asset.prompt) setPromptText(asset.prompt);
      if (asset.ingredientIds && asset.ingredientIds.length > 0) {
        setPromptAttachments(asset.ingredientIds);
      }
      setPromptSettings((p) => ({
        ...p,
        mode: asset.kind === 'video' ? 'video' : 'image',
      }));
      showToast('已将提示词和素材填入底部创作栏');
    },
    [setPromptSettings, showToast]
  );

  const addAssetToPrompt = useCallback(
    (assetIds: string[]) => {
      setPromptAttachments((prev) => Array.from(new Set([...prev, ...assetIds])));
      showToast(`已将 ${assetIds.length} 个素材添加到提示词`);
    },
    [showToast]
  );

  // ---- Dataset Config & Export ----
  const updateCollectionDatasetConfig = useCallback(
    (
      collectionId: string,
      patch: {
        name?: string;
        datasetType?: DatasetType;
        triggerWord?: string;
        scheme?: DatasetScheme;
        captionMode?: CaptionMode;
        sourceCollectionIds?: string[];
      }
    ) => {
      apiClient
        .patchCollection(collectionId, patch)
        .then((upd) => {
          setCollections((prev) => upsertById(prev, upd));
          showToast('已更新数据集配置');
        })
        .catch((err) => showToast(`保存数据集配置失败：${err.message}`));
    },
    [showToast]
  );

  const exportCollectionDataset = useCallback(
    async (collectionId: string, prependTrigger = true) => {
      try {
        const col = collections.find((c) => c.id === collectionId);
        const res = await apiClient.exportCollectionZip(collectionId, prependTrigger);
        const link = document.createElement('a');
        link.href = res.downloadUrl;
        link.download = res.filename;
        link.click();
        showToast(
          col?.datasetType === 'annotation'
            ? `已导出 ${res.filename}（${res.itemCount} 张图片 + 标注 + manifest）`
            : `已导出 ${res.filename}（${res.itemCount} 对图文 + manifest）`
        );
      } catch (err) {
        showToast(`导出失败：${err instanceof Error ? err.message : String(err)}`);
      }
    },
    [collections, showToast]
  );

  // ---- Upscale & Caption ----
  const upscaleAssets = useCallback(
    async (assetIds: string[], scale: '2x' | '4x' = '2x') => {
      const targets = assetIds.filter((id) =>
        assets.some((a) => a.id === id && !a.trashed && a.kind === 'image')
      );
      if (targets.length === 0) {
        showToast('请选择至少一张图片进行放大');
        return;
      }
      try {
        const job = await apiClient.startUpscaleJob(targets, scale);
        setUpscaleJob(job);
        setAssets((prev) => syncAssetsWithUpscaleJob(prev, job));
        showToast(
          targets.length > 1
            ? `已提交 ${targets.length} 张图片至 SeedVR2 放大队列`
            : '已提交至 SeedVR2 放大队列'
        );
      } catch (err) {
        showToast(`放大启动失败：${err instanceof Error ? err.message : String(err)}`);
      }
    },
    [assets, showToast]
  );

  const cancelUpscaleJob = useCallback(async () => {
    try {
      const res = await apiClient.cancelUpscaleJob();
      setUpscaleJob(res.job);
      setAssets((prev) => syncAssetsWithUpscaleJob(prev, res.job));
    } catch (err) {
      showToast(`停止放大失败：${err instanceof Error ? err.message : String(err)}`);
    }
  }, [showToast]);

  const dismissUpscaleJob = useCallback(() => {
    setUpscaleJob(null);
  }, []);

  const captionAssets = useCallback(
    async (assetIds: string[], modelName?: string, mode: CaptionMode = 'long') => {
      const targets = assetIds.filter((id) =>
        assets.some((a) => a.id === id && !a.trashed && a.kind === 'image')
      );
      if (targets.length === 0) {
        showToast('请选择至少一张图片执行打标');
        return;
      }
      setAssets((prev) =>
        prev.map((a) => (targets.includes(a.id) ? { ...a, captionStatus: 'running' } : a))
      );
      try {
        const res = await apiClient.captionAssets(targets, modelName, mode);
        if (res.offline) {
          setAssets((prev) =>
            prev.map((a) =>
              targets.includes(a.id)
                ? { ...a, captionStatus: a.description ? 'done' : 'none' }
                : a
            )
          );
        } else {
          setAssets((prev) => {
            let next = prev;
            res.updated.forEach((u) => {
              next = upsertById(next, u);
            });
            return next;
          });
        }
      } catch (err) {
        setAssets((prev) =>
          prev.map((a) =>
            targets.includes(a.id) ? { ...a, captionStatus: a.description ? 'done' : 'none' } : a
          )
        );
        showToast(`打标失败：${err instanceof Error ? err.message : String(err)}`);
      }
    },
    [assets, showToast]
  );

  const updateAssetCaption = useCallback(
    async (assetId: string, caption: string) => {
      try {
        const upd = await apiClient.patchAsset(assetId, { caption });
        setAssets((prev) => upsertById(prev, upd));
        showToast('已保存打标内容');
      } catch (err) {
        showToast(`保存失败：${err instanceof Error ? err.message : String(err)}`);
      }
    },
    [showToast]
  );

  const updateAssetDescription = useCallback(
    async (assetId: string, description: string) => {
      try {
        const upd = await apiClient.patchAsset(assetId, { description });
        setAssets((prev) => upsertById(prev, upd));
        showToast('已保存描述性打标');
      } catch (err) {
        showToast(`保存失败：${err instanceof Error ? err.message : String(err)}`);
      }
    },
    [showToast]
  );

  const loadAssetI2iInstructions = useCallback(
    async (assetId: string): Promise<AssetI2iInstruction[]> => {
      try {
        const res = await apiClient.getAssetI2iInstructions(assetId);
        return res.items;
      } catch (err) {
        showToast(
          `读取指令性打标失败：${err instanceof Error ? err.message : String(err)}`
        );
        return [];
      }
    },
    [showToast]
  );

  const saveAssetI2iInstruction = useCallback(
    async (
      assetId: string,
      collectionId: string,
      instruction: string
    ): Promise<AssetI2iInstruction[] | null> => {
      try {
        const res = await apiClient.updateAssetI2iInstruction(
          assetId,
          collectionId,
          instruction
        );
        showToast('已保存指令性打标');
        return res.items;
      } catch (err) {
        showToast(`保存失败：${err instanceof Error ? err.message : String(err)}`);
        return null;
      }
    },
    [showToast]
  );

  // ---- Real Pillow Cropping ----
  const applyAssetCrop = useCallback(
    async (assetId: string, box: CropBox) => {
      try {
        const upd = await apiClient.cropAsset(assetId, box);
        setAssets((prev) => upsertById(prev, upd));
        setPairingRefreshTick((t) => t + 1);
        showToast(`已裁切“${upd.title}” (${upd.dimensions || ''})`);
      } catch (err) {
        showToast(`裁切失败：${err instanceof Error ? err.message : String(err)}`);
      }
    },
    [showToast]
  );

  const skipAssetCrop = useCallback(
    async (assetId: string) => {
      try {
        const upd = await apiClient.skipCropAsset(assetId);
        setAssets((prev) => upsertById(prev, upd));
        showToast('已标记为跳过裁切（保留原比例）');
      } catch (err) {
        showToast(`操作失败：${err instanceof Error ? err.message : String(err)}`);
      }
    },
    [showToast]
  );

  const restoreAssetCrop = useCallback(
    async (assetId: string) => {
      try {
        const upd = await apiClient.restoreCropAsset(assetId);
        setAssets((prev) => upsertById(prev, upd));
        setPairingRefreshTick((t) => t + 1);
        showToast('已还原未裁切原图');
      } catch (err) {
        showToast(`还原失败：${err instanceof Error ? err.message : String(err)}`);
      }
    },
    [showToast]
  );

  const applyAssetMask = useCallback(
    async (
      assetId: string,
      image: File,
      maskData: unknown[],
      maskBase?: Blob | File | null
    ): Promise<MediaAsset | null> => {
      try {
        const upd = await apiClient.updateAssetMask(
          assetId,
          image,
          maskData,
          maskBase
        );
        setAssets((prev) => upsertById(prev, upd));
        setPairingRefreshTick((t) => t + 1);
        showToast(`已保存“${upd.title}”的打码结果`);
        return upd;
      } catch (err) {
        showToast(`保存打码失败：${err instanceof Error ? err.message : String(err)}`);
        return null;
      }
    },
    [showToast]
  );

  const createMaskedAsset = useCallback(
    async (
      collectionId: string | null,
      image: File,
      maskData: unknown[],
      maskBase?: Blob | File | null
    ): Promise<MediaAsset | null> => {
      try {
        const payload = await apiClient.uploadAssets([image], collectionId, {
          maskData,
          maskBase,
        });
        const created = payload.assets?.[0] || null;
        if (!created) throw new Error('上传未返回新资产');
        setAssets((prev) => upsertById(prev, created, true));
        setPairingRefreshTick((t) => t + 1);
        showToast(`已生成打码资产“${created.title}”`);
        return created;
      } catch (err) {
        showToast(`生成打码资产失败：${err instanceof Error ? err.message : String(err)}`);
        return null;
      }
    },
    [showToast]
  );

  const autoCropAssets = useCallback(
    async (assetIds: string[]) => {
      const targets = assetIds.filter((id) =>
        assets.some((a) => a.id === id && !a.trashed && a.kind === 'image')
      );
      if (targets.length === 0) {
        showToast('请选择至少一张图片进行自动裁切');
        return;
      }
      try {
        const res = await apiClient.autoCropAssets(targets);
        setAssets((prev) => {
          let next = prev;
          res.updated.forEach((u) => {
            next = upsertById(next, u);
          });
          return next;
        });
        setPairingRefreshTick((t) => t + 1);
      } catch (err) {
        showToast(`自动裁切失败：${err instanceof Error ? err.message : String(err)}`);
      }
    },
    [assets, showToast]
  );

  // ---- Server Status & Control ----
  const testServerInstance = useCallback(
    async (id: string) => {
      try {
        const upd = await apiClient.testServer(id);
        setServers((prev) => upsertById(prev, upd));
      } catch (err) {
        showToast(`检测失败：${err instanceof Error ? err.message : String(err)}`);
      }
    },
    [showToast]
  );

  const toggleServerPower = useCallback(
    async (id: string) => {
      try {
        const upd = await apiClient.toggleServerPower(id);
        setServers((prev) => upsertById(prev, upd));
      } catch (err) {
        showToast(`切换失败：${err instanceof Error ? err.message : String(err)}`);
      }
    },
    [showToast]
  );

  const releaseServerInstance = useCallback(
    async (id: string) => {
      try {
        const upd = await apiClient.releaseServer(id);
        setServers((prev) => upsertById(prev, upd));
      } catch (err) {
        showToast(`释放失败：${err instanceof Error ? err.message : String(err)}`);
      }
    },
    [showToast]
  );

  const confirmColabDriveAuth = useCallback(
    async (id: string) => {
      try {
        const upd = await apiClient.confirmColabDriveAuth(id);
        setServers((prev) => upsertById(prev, upd));
      } catch (err) {
        showToast(`确认授权失败：${err instanceof Error ? err.message : String(err)}`);
      }
    },
    [showToast]
  );

  const selectServerInstance = useCallback(
    async (id: string) => {
      try {
        const list = await apiClient.selectServer(id);
        setServers(list);
      } catch (err) {
        showToast(`切换默认节点失败：${err instanceof Error ? err.message : String(err)}`);
      }
    },
    [showToast]
  );

  const addServerInstance = useCallback(
    async (input: {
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
    }): Promise<ServerInstance | null> => {
      try {
        const created = await apiClient.addServer(input);
        setServers((prev) => {
          const next = prev.map((s) =>
            created.active && s.kind === input.kind && s.id !== created.id
              ? { ...s, active: false }
              : s
          );
          return upsertById(next, created);
        });
        showToast(`已添加节点“${created.name}”`);
        return created;
      } catch (err) {
        showToast(`添加节点失败：${err instanceof Error ? err.message : String(err)}`);
        return null;
      }
    },
    [showToast]
  );

  const updateServerInstance = useCallback(
    async (
      id: string,
      patch: Partial<ServerInstance> & {
        token?: string;
        clearToken?: boolean;
        password?: string;
        clearPassword?: boolean;
        config?: Record<string, unknown>;
      }
    ) => {
      try {
        const upd = await apiClient.updateServer(id, patch);
        setServers((prev) => upsertById(prev, upd));
      } catch (err) {
        showToast(`更新节点失败：${err instanceof Error ? err.message : String(err)}`);
      }
    },
    [showToast]
  );

  const deleteServerInstance = useCallback(
    async (id: string) => {
      try {
        const list = await apiClient.deleteServer(id);
        setServers(list);
      } catch (err) {
        showToast(`删除节点失败：${err instanceof Error ? err.message : String(err)}`);
      }
    },
    [showToast]
  );

  // ---- Training Queue ----
  const enqueueTrainingJob = useCallback(
    async (input: TrainingEnqueueInput) => {
      try {
        const job = await apiClient.enqueueTrainingJob(input);
        setTrainingJobs((prev) => upsertById(prev, job, true));
        return job;
      } catch (err) {
        showToast(`推送训练失败：${err instanceof Error ? err.message : String(err)}`);
        return null;
      }
    },
    [showToast]
  );

  const continueTrainingJob = useCallback(
    async (jobId: string, extraEpochs = 10, serverId?: string) => {
      try {
        const upd = await apiClient.continueTrainingJob(jobId, extraEpochs, serverId);
        setTrainingJobs((prev) => upsertById(prev, upd));
      } catch (err) {
        showToast(`续训失败：${err instanceof Error ? err.message : String(err)}`);
      }
    },
    [showToast]
  );

  const resumeTrainingJob = useCallback(
    async (jobId: string) => {
      try {
        const upd = await apiClient.resumeTrainingJob(jobId);
        setTrainingJobs((prev) => upsertById(prev, upd));
      } catch (err) {
        showToast(`继续完成失败：${err instanceof Error ? err.message : String(err)}`);
      }
    },
    [showToast]
  );

  const pauseTrainingJob = useCallback(
    async (jobId: string) => {
      try {
        const upd = await apiClient.pauseTrainingJob(jobId);
        setTrainingJobs((prev) => upsertById(prev, upd));
        showToast('已请求暂停：当前 epoch 结束后保存 state 并暂停');
      } catch (err) {
        showToast(`暂停失败：${err instanceof Error ? err.message : String(err)}`);
      }
    },
    [showToast]
  );

  const stopTrainingJob = useCallback(
    async (jobId: string, releaseColab?: boolean) => {
      try {
        const upd = await apiClient.stopTrainingJob(jobId, releaseColab);
        setTrainingJobs((prev) => upsertById(prev, upd));
      } catch (err) {
        showToast(`停止失败：${err instanceof Error ? err.message : String(err)}`);
      }
    },
    [showToast]
  );

  const retryTrainingJob = useCallback(
    async (jobId: string) => {
      try {
        const upd = await apiClient.retryTrainingJob(jobId);
        setTrainingJobs((prev) => upsertById(prev, upd));
      } catch (err) {
        showToast(`重试失败：${err instanceof Error ? err.message : String(err)}`);
      }
    },
    [showToast]
  );

  const deleteTrainingJob = useCallback(
    async (jobId: string) => {
      try {
        await apiClient.deleteTrainingJob(jobId);
        setTrainingJobs((prev) => prev.filter((j) => j.id !== jobId));
      } catch (err) {
        showToast(`删除失败：${err instanceof Error ? err.message : String(err)}`);
      }
    },
    [showToast]
  );

  const stopRemoteTrainingRun = useCallback(
    async (serverId: string, releaseColab?: boolean) => {
      try {
        await apiClient.stopRemoteTrainingRun(serverId, releaseColab);
        setRemoteActiveRuns((prev) => prev.filter((r) => r.serverId !== serverId));
        void refreshRemoteTrainingRuns(true, true, true, true);
      } catch (err) {
        showToast(`停止远端训练失败：${err instanceof Error ? err.message : String(err)}`);
      }
    },
    [refreshRemoteTrainingRuns, showToast]
  );

  const deleteRemoteTrainingRun = useCallback(
    async (serverId: string, runId: string) => {
      try {
        await apiClient.deleteRemoteTrainingRun(serverId, runId);
        setRemoteHistoryRuns((prev) =>
          prev.filter((item) => !(item.serverId === serverId && item.id === runId))
        );
        void refreshRemoteTrainingRuns(true, true, true, true);
      } catch (err) {
        showToast(`删除远端记录失败：${err instanceof Error ? err.message : String(err)}`);
      }
    },
    [refreshRemoteTrainingRuns, showToast]
  );

  const uploadTrainingJobToHf = useCallback(
    async (
      jobId: string,
      executor: 'auto' | 'modal-cpu' | 'fizgig-host' = 'auto',
      targetLora?: string
    ) => {
      try {
        const upd = await apiClient.uploadTrainingJobToHf(jobId, executor, targetLora);
        setTrainingJobs((prev) => upsertById(prev, upd));
      } catch (err) {
        showToast(`触发 HF 上传失败：${err instanceof Error ? err.message : String(err)}`);
      }
    },
    [showToast]
  );

  const visibleRemoteTrainingRuns = useMemo(
    () =>
      remoteActiveRuns.filter(
        (r) =>
          !(
            r.matchedJobId &&
            trainingJobs.some(
              (j) =>
                j.id === r.matchedJobId &&
                (j.phase === 'uploading' || j.phase === 'training')
            )
          )
      ),
    [remoteActiveRuns, trainingJobs]
  );

  // ---- Global Pi Agent ----
  const createAgentSession = useCallback(
    async (model = 'Gemini 2.5 Pro') => {
      try {
        const ses = await apiClient.createAgentSession(model);
        setAgentSessions((prev) => [ses, ...prev]);
        setActiveAgentSessionId(ses.id);
        return ses;
      } catch (err) {
        showToast(`新建会话失败：${err instanceof Error ? err.message : String(err)}`);
        return null;
      }
    },
    [showToast]
  );

  const appendAgentMessage = useCallback((sessionId: string, msg: AgentMessage) => {
    setAgentSessions((prev) =>
      prev.map((s) =>
        s.id === sessionId
          ? {
              ...s,
              updatedAt: Date.now(),
              messages: [...s.messages, msg],
            }
          : s
      )
    );
  }, []);

  const updateAgentMessage = useCallback(
    (sessionId: string, messageId: string, patch: Partial<AgentMessage>) => {
      setAgentSessions((prev) =>
        prev.map((s) =>
          s.id === sessionId
            ? {
                ...s,
                updatedAt: Date.now(),
                messages: s.messages.map((m) => (m.id === messageId ? { ...m, ...patch } : m)),
              }
            : s
        )
      );
    },
    []
  );

  const updateAgentSessionModel = useCallback(
    async (sessionId: string, model: string) => {
      setAgentSessions((prev) => prev.map((s) => (s.id === sessionId ? { ...s, model } : s)));
      try {
        const upd = await apiClient.patchAgentSession(sessionId, { model });
        setAgentSessions((prev) => upsertById(prev, upd));
      } catch {
        // ignore transient error
      }
    },
    []
  );

  const sendAgentMessage = useCallback(
    async (sessionId: string, text: string) => {
      const targetCol = route === 'collection' ? activeCollectionId : null;
      const res = await apiClient.sendAgentMessage(sessionId, text, selectedIds, targetCol);
      setAgentSessions((prev) =>
        prev.map((s) =>
          s.id === sessionId
            ? {
                ...s,
                updatedAt: res.agentMessage.createdAt,
                title: s.messages.length <= 1 ? text.slice(0, 24) : s.title,
                messages: [...s.messages, res.userMessage, res.agentMessage],
              }
            : s
        )
      );
      return res;
    },
    [route, activeCollectionId, selectedIds]
  );

  const resetDemo = useCallback(async () => {
    try {
      const snap = await apiClient.resetWorkspace();
      applySnapshot(snap);
      setActiveCollectionId(null);
      setRoute('library');
      setPromptText('');
      clearSelection();
    } catch (err) {
      showToast(`重置失败：${err instanceof Error ? err.message : String(err)}`);
    }
  }, [applySnapshot, clearSelection, showToast]);

  const executeImport = useCallback(
    async (payload: ImportExecutePayload) => {
      const res = await apiClient.executeImport(payload);
      applySnapshot(res.workspace);
      if (res.collectionsCreated > 0 || res.assetsImported > 0) {
        setActiveCollectionId(null);
        setRoute('library');
      }
      return res;
    },
    [applySnapshot]
  );

  // Visible filtered assets & collections for current view
  const collectionSort: CollectionSortConfig = appSettings.collectionSort || DEFAULT_COLLECTION_SORT;
  const canvasCollectionSort: CollectionSortConfig =
    appSettings.canvasCollectionSort || DEFAULT_COLLECTION_SORT;

  const setCollectionSort = useCallback(
    (next: CollectionSortConfig) => {
      setAppSettings((prev) => ({ ...prev, collectionSort: next }));
    },
    [setAppSettings]
  );
  const setCanvasCollectionSort = useCallback(
    (next: CollectionSortConfig) => {
      setAppSettings((prev) => ({ ...prev, canvasCollectionSort: next }));
    },
    [setAppSettings]
  );

  const sortCollectionsWith = useCallback(
    (list: CollectionItem[], sort: CollectionSortConfig): CollectionItem[] => {
      const mul = sort.direction === 'asc' ? 1 : -1;
      return [...list].sort((a, b) => {
        if (sort.field === 'name') {
          return (
            a.name.localeCompare(b.name, 'zh-CN', { numeric: true, sensitivity: 'base' }) * mul
          );
        }
        if (sort.field === 'created') {
          const diff = a.createdAt - b.createdAt;
          if (diff !== 0) return diff * mul;
          return a.name.localeCompare(b.name, 'zh-CN', { numeric: true, sensitivity: 'base' });
        }
        if (sort.field === 'type') {
          const ra = DATASET_TYPE_SORT_RANK[(a.datasetType || 'normal') as DatasetType] ?? 9;
          const rb = DATASET_TYPE_SORT_RANK[(b.datasetType || 'normal') as DatasetType] ?? 9;
          if (ra !== rb) return (ra - rb) * mul;
          return a.name.localeCompare(b.name, 'zh-CN', { numeric: true, sensitivity: 'base' });
        }
        if (sort.field === 'count') {
          const diff = getCollectionAssetCount(a.id) - getCollectionAssetCount(b.id);
          if (diff !== 0) return diff * mul;
          return a.name.localeCompare(b.name, 'zh-CN', { numeric: true, sensitivity: 'base' });
        }
        // Default: 'updated'
        const ua = a.updatedAt ?? a.createdAt;
        const ub = b.updatedAt ?? b.createdAt;
        const diff = ua - ub;
        if (diff !== 0) return diff * mul;
        return a.name.localeCompare(b.name, 'zh-CN', { numeric: true, sensitivity: 'base' });
      });
    },
    [getCollectionAssetCount]
  );
  const sortCollections = useCallback(
    (list: CollectionItem[]): CollectionItem[] => sortCollectionsWith(list, collectionSort),
    [collectionSort, sortCollectionsWith]
  );
  const sortCanvasCollections = useCallback(
    (list: CollectionItem[]): CollectionItem[] =>
      sortCollectionsWith(list, canvasCollectionSort),
    [canvasCollectionSort, sortCollectionsWith]
  );

  const baseVisibleCollections = useMemo(() => {
    if (route === 'trash') return [];
    const activeIds = new Set(collections.filter((c) => !c.trashed).map((c) => c.id));
    const insideCollection = route === 'collection' && Boolean(activeCollectionId);
    return collections.filter((c) => {
      if (c.trashed) return false;
      if (insideCollection) return c.parentId === activeCollectionId;
      // Top-level library view: include parentless collections plus orphans
      // whose parent was deleted/trashed so restored collections stay visible.
      return !c.parentId || !activeIds.has(c.parentId);
    });
  }, [route, activeCollectionId, collections]);
  const visibleCollections = useMemo(
    () => sortCollections(baseVisibleCollections),
    [baseVisibleCollections, sortCollections]
  );
  const visibleCanvasCollections = useMemo(
    () => sortCanvasCollections(baseVisibleCollections),
    [baseVisibleCollections, sortCanvasCollections]
  );

  const visibleAssets = useMemo(() => {
    const activeCol =
      route === 'collection' && activeCollectionId
        ? collections.find((c) => c.id === activeCollectionId) || null
        : null;
    const isMergedView = Boolean(
      activeCol && (activeCol.sourceCollectionIds?.length ?? 0) > 0 && activeCol.datasetType !== 'i2i'
    );
    const mergedSourceSet = isMergedView && activeCol
      ? new Set(getResolvedCollectionAssets(activeCol.id, true).map((a) => a.id))
      : null;
    const targetCol = route === 'collection' ? activeCollectionId : null;
    const annotationSourceAssets =
      route === 'collection' && activeCol?.datasetType === 'annotation'
        ? annotationDatasets[activeCol.id]?.assets ?? []
        : null;
    const sourceAssets = annotationSourceAssets ?? assets;
    const filtered = sourceAssets.filter((a) => {
      if (route === 'trash') return a.trashed;
      if (a.trashed && !a.unavailable) return false;
      if (annotationSourceAssets) {
        // Annotation views show only assets linked by the active dataset.
      } else if (mergedSourceSet) {
        if (!mergedSourceSet.has(a.id)) return false;
      } else if (a.collectionId !== targetCol) {
        return false;
      }

      return true;
    });

    const sorted = [...filtered];
    sorted.sort((a, b) => b.createdAt - a.createdAt);
    return sorted;
  }, [
    annotationDatasets,
    assets,
    collections,
    route,
    activeCollectionId,
    getResolvedCollectionAssets,
  ]);

  const allActiveAssets = useMemo(() => assets.filter((a) => !a.trashed), [assets]);
  const trashedAssets = useMemo(() => assets.filter((a) => a.trashed), [assets]);
  const trashedCollections = useMemo(() => collections.filter((c) => c.trashed), [collections]);

  const activeCollectionPairs = useMemo(() => {
    if (route !== 'collection' || !activeCollectionId) return [];
    const col = collections.find((c) => c.id === activeCollectionId);
    if (col?.datasetType !== 'i2i') return [];
    const resolved = getResolvedCollectionPairs(activeCollectionId);
    return resolved;
  }, [route, activeCollectionId, collections, getResolvedCollectionPairs]);

  const resolvedTrainingJobs = useMemo(() => {
    if (trainingJobs.length === 0 || collections.length === 0) return trainingJobs;
    const colById = new Map(collections.map((c) => [c.id, c]));
    return trainingJobs.map((job) => {
      const liveDsName = job.datasetId ? colById.get(job.datasetId)?.name : undefined;
      const cfg = job.sampleConfig;
      const valId = cfg?.valCollectionId || '';
      const valCol = valId ? colById.get(valId) : undefined;
      const liveValName =
        valCol && valCol.datasetType === 'i2i_val' ? valCol.name : undefined;
      const dsChanged = Boolean(liveDsName && liveDsName !== job.datasetName);
      const valChanged = Boolean(liveValName && cfg && liveValName !== cfg.valCollectionName);
      const clearInvalidVal = Boolean(cfg && valId && !liveValName);
      if (!dsChanged && !valChanged && !clearInvalidVal) return job;
      const nextSampleConfig =
        cfg && (valChanged || clearInvalidVal)
          ? {
              ...cfg,
              ...(clearInvalidVal
                ? {
                    valCollectionId: null,
                    valCollectionName: '',
                    valCollectionType: '',
                    refCollectionId: '',
                    refAssetIds: [],
                    refs: [],
                  }
                : {}),
              ...(valChanged ? { valCollectionName: liveValName } : {}),
            }
          : cfg;
      return {
        ...job,
        datasetName: liveDsName || job.datasetName,
        sampleConfig: nextSampleConfig,
      };
    });
  }, [trainingJobs, collections]);

  return {
    projectTitle,
    setProjectTitle,
    projectCoverId,
    setProjectCoverId,
    workspaces,
    activeWorkspaceId,
    workspaceSummaries,
    refreshWorkspaces,
    refreshWorkspaceSummaries,
    switchWorkspace,
    createWorkspace,
    renameWorkspace,
    deleteWorkspace,
    toggleWorkspacePin,
    assets,
    setAssets,
    allActiveAssets,
    trashedAssets,
    trashedCollections,
    collections,
    i2iPairs,
    annotationDatasets,
    annotationSummaries,
    loadAnnotationDataset,
    activeCollectionPairs,
    getResolvedCollectionPairs,
    getResolvedCollectionAssets,
    getEffectiveCollectionIds,
    syncCollectionI2IPairs,
    appSettings,
    setAppSettings,
    promptSettings,
    setPromptSettings,
    agentConfig,
    setAgentConfig,
    route,
    setRoute,
    refreshWorkspace,
    activeCollectionId,
    activePairingCollectionId,
    setActivePairingCollectionId,
    pairingRefreshTick,
    openCollection,
    openLibraryRoot,
    openMaskDesk,
    maskDeskSeed,
    openPairing,
    navigateBack,
    canNavigateBack,
    navHistory,
    editingAssetId,
    editorSubMode,
    setEditorSubMode,
    openAssetEditor,
    sidebarCollapsed,
    setSidebarCollapsed,
    libraryTreeExpanded,
    setLibraryTreeExpanded,
    libraryTreeHeight,
    libraryTreeAutoFit,
    setLibraryTreeHeight,
    sidebarWidth,
    setSidebarWidth,
    sidebarOrder,
    setSidebarOrder,
    selectedIds,
    syncSelectionAndAttachments,
    clearSelection,
    promptText,
    setPromptText,
    promptAttachments,
    setPromptAttachments,
    startFrameId,
    setStartFrameId,
    endFrameId,
    setEndFrameId,
    toasts,
    showToast,
    dismissToast,
    getDescendantCollectionIds,
    getCollectionAssetCount,
    getCollectionCoverUrl,
    toggleFavoriteAsset,
    toggleFavoriteCollection,
    renameAsset,
    renameCollection,
    duplicateAsset,
    duplicateAssets,
    moveAssetsToCollection,
    moveCollectionsToParent,
    duplicateCollections,
    copyAssetsToCollection,
    transferCollectionAssets,
    trashAssets,
    trashCollection,
    restoreCollection,
    restoreAssets,
    restoreFromArchive,
    deleteFromArchive,
    restoreAllTrash,
    emptyTrash,
    createCollection,
    createPairingProject,
    sendCollectionToPairing,
    sendAssetsToPairing,
    pastePairingPairs,
    appendUploadedAssets,
    createCollectionFromSelection,
    toggleCollectionExpanded,
    addUploadedFiles,
    submitPrompt,
    reusePromptFromAsset,
    addAssetToPrompt,
    updateCollectionDatasetConfig,
    exportCollectionDataset,
    upscaleAssets,
    upscaleJob,
    cancelUpscaleJob,
    dismissUpscaleJob,
    captionAssets,
    updateAssetCaption,
    updateAssetDescription,
    loadAssetI2iInstructions,
    saveAssetI2iInstruction,
    applyAssetCrop,
    applyAssetMask,
    createMaskedAsset,
    skipAssetCrop,
    restoreAssetCrop,
    autoCropAssets,
    servers,
    testServerInstance,
    toggleServerPower,
    releaseServerInstance,
    confirmColabDriveAuth,
    selectServerInstance,
    addServerInstance,
    updateServerInstance,
    deleteServerInstance,
    trainingJobs: resolvedTrainingJobs,
    remoteActiveRuns,
    visibleRemoteTrainingRuns,
    remoteHistoryRuns,
    remoteTrainingLoading,
    refreshRemoteTrainingRuns,
    stopRemoteTrainingRun,
    deleteRemoteTrainingRun,
    uploadTrainingJobToHf,
    enqueueTrainingJob,
    continueTrainingJob,
    resumeTrainingJob,
    pauseTrainingJob,
    stopTrainingJob,
    retryTrainingJob,
    deleteTrainingJob,
    agentSessions,
    activeAgentSessionId,
    setActiveAgentSessionId,
    createAgentSession,
    appendAgentMessage,
    updateAgentMessage,
    updateAgentSessionModel,
    sendAgentMessage,
    executeImport,
    resetDemo,
    collectionSort,
    setCollectionSort,
    canvasCollectionSort,
    setCanvasCollectionSort,
    sortCollections,
    sortCanvasCollections,
    visibleCollections,
    visibleCanvasCollections,
    visibleAssets,
  };
}
