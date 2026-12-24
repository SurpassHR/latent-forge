import { apiClient } from '../../services/apiClient';
import type {
  CollectionItem,
  MaskDeskSeed,
  MediaAsset,
} from '../../types/flow';
import {
  BAR_WIDTH_MAX,
  BAR_WIDTH_MIN,
  BRUSH_SIZE_MAX,
  BRUSH_SIZE_MIN,
  MIN_REGION_PIXELS,
  MODE_KEYS,
  OVERLAY_ACCENT,
  TOOLS,
  TOOL_KEYS,
  canvasToBlob,
  clamp,
  cleanCollectionName,
  cloneEffects,
  collectionPathLabel,
  createBarTransform,
  createBrushTransform,
  createRectTransform,
  defaultMaskedCollectionName,
  downloadBlob,
  drawBarLineHighlight,
  drawBrushHighlight,
  drawRectHighlight,
  ensureEffectTransform,
  ensureImageFilename,
  findEditableEffectAtPoint,
  formatBytes,
  formatDimensions,
  getTransformFrame,
  hitTestTransform,
  imageMimeForFilename,
  isBrushEffect,
  isColorableEffect,
  isColorableType,
  isEditableEffect,
  isImageFile,
  makeZip,
  MOSAIC_OPACITY_MAX,
  MOSAIC_OPACITY_MIN,
  naturalCompare,
  normalizeHexColor,
  outputName,
  randomColor,
  renderBarLine,
  renderBrushEffect,
  renderEffect,
  renderItemCanvas,
  restoredEffects,
  supportsEffectOpacity,
  uid,
  uniqueLocalCollectionName,
  uniqueOutputNames,
} from './engine';
import { demoFiles } from './demoImages';
import {
  MaskDeskPersistence,
  persistenceErrorMessage,
  type PersistedSnapshot,
} from './storage';
import {
  loadMaskToolSettings,
  saveMaskToolSettings,
  subscribeMaskToolSettings,
  type MaskToolSettings,
} from './toolSettings';
import type {
  MaskDeskSeed as LocalMaskDeskSeed,
  MaskEditMode,
  MaskEffect,
  MaskExportRun,
  MaskFormat,
  MaskImageItem,
  MaskInputFile,
  MaskPoint,
  MaskSingleUploadEntry,
  MaskSingleUploadFailure,
  MaskSourceInfo,
  MaskStatus,
  MaskStatusTone,
  MaskToolId,
  MaskTransform,
  MaskUploadedEntry,
  MaskUploadFailure,
  MaskViewport,
} from './types';

export type MaskDeskSeedValue = MaskDeskSeed | LocalMaskDeskSeed;

const MIN_VIEW_ZOOM = 0.25;
const MAX_VIEW_ZOOM = 8;
const WHEEL_ZOOM_SPEED = 0.0015;
const MARQUEE_THRESHOLD_PX = 3;

export interface MaskDeskControllerOptions {
  /** Persist the queue/effects to IndexedDB (disabled for embedded editor use). */
  persistence?: boolean;
  /** Allow paste/drop file import on window (disabled for embedded editor use). */
  allowFileImport?: boolean;
}

export interface MaskDeskHost {
  workspaceId: string | null;
  collections: CollectionItem[];
  assets: MediaAsset[];
  getResolvedCollectionAssets: (collectionId: string) => MediaAsset[];
  createCollection: (
    name: string,
    parentId: string | null,
    datasetType: 'normal' | 't2i'
  ) => Promise<CollectionItem | null>;
  onAssetsUploaded: (assets: MediaAsset[]) => void;
  onRefreshWorkspace: () => Promise<void>;
}

export interface MaskDeskDomRefs {
  root: HTMLDivElement | null;
  canvasFrame: HTMLDivElement | null;
  editorCanvas: HTMLCanvasElement | null;
  overlayCanvas: HTMLCanvasElement | null;
  fileInput: HTMLInputElement | null;
  folderInput: HTMLInputElement | null;
}

export interface MaskImportModalState {
  open: boolean;
  collectionId: string;
  importing: boolean;
  status: MaskStatus;
}

export interface MaskExportModalState {
  open: boolean;
  targetCollectionId: string;
  targetTouched: boolean;
  parentId: string | null;
  collectionName: string;
  datasetType: 'normal' | 't2i';
  exporting: boolean;
  progressVisible: boolean;
  progressText: string;
  progressPercent: number;
  status: MaskStatus;
  resultKind: 'single' | 'batch' | null;
  lastSingleKey: string | null;
  singleUploads: Map<string, MaskSingleUploadEntry>;
  singleFailure: MaskSingleUploadFailure | null;
  exportRun: MaskExportRun | null;
  lastExportScope: 'current' | 'all' | null;
}

export interface MaskDeskState {
  images: MaskImageItem[];
  selectedId: string | null;
  mode: MaskEditMode;
  tool: MaskToolId;
  strengths: Record<MaskToolId, number>;
  brushSizes: { mosaic: number; blur: number; eraser: number };
  barWidth: number;
  heartColor: string;
  barColor: string;
  randomColorModes: { heart: boolean; bar: boolean };
  lastRandomHues: { heart: number | null; bar: number | null };
  format: MaskFormat;
  hoverEffectId: string | null;
  selectedEffectId: string | null;
  selectedEffectIds: string[];
  pointer: { cssX: number; cssY: number; inside: boolean; hasPosition: boolean };
  brushControlActive: boolean;
  surface: { width: number; height: number; dpr: number };
  view: MaskViewport;
  exporting: boolean;
  copying: boolean;
  packingProgress: { current: number; total: number } | null;
  dragging: boolean;
  dragOverlay: boolean;
  selectionHint: { text: string; visible: boolean };
  toast: { message: string; error: boolean; visible: boolean; seq: number };
  persistenceWarning: string | null;
  importModal: MaskImportModalState;
  exportModal: MaskExportModalState;
}

interface BrushDrag {
  mode: 'brush';
  pointerId: number;
  tool: MaskToolId;
  points: MaskPoint[];
  radius: number;
  strength: number;
  currentX: number;
  currentY: number;
}

interface LineDrag {
  mode: 'line';
  pointerId: number;
  startX: number;
  startY: number;
  currentX: number;
  currentY: number;
  width: number;
  color: string;
}

interface RectDrag {
  mode: 'rect';
  pointerId: number;
  startX: number;
  startY: number;
  currentX: number;
  currentY: number;
  color: string;
}

interface TransformDrag {
  mode: 'transform';
  transformType: 'move' | 'resize' | 'rotate';
  handle: string | null;
  pointerId: number;
  effectId: string;
  originTransform: MaskTransform;
  startCssX: number;
  startCssY: number;
  resizeOriginHandle: { x: number; y: number } | null;
  lastPointerAngle: number;
  rawRotation: number;
  startFrame: {
    center: MaskPoint;
    halfWidth: number;
    halfHeight: number;
    ux: MaskPoint;
    uy: MaskPoint;
    rotation: number;
    scaleX: number;
    scaleY: number;
  };
  changed: boolean;
}

interface PanDrag {
  mode: 'pan';
  pointerId: number;
  startClientX: number;
  startClientY: number;
  originPanX: number;
  originPanY: number;
}

interface MarqueeDrag {
  mode: 'marquee';
  pointerId: number;
  startCssX: number;
  startCssY: number;
  currentCssX: number;
  currentCssY: number;
  additive: boolean;
  moved: boolean;
  originIds: string[];
  originPrimary: string | null;
  baseIds: string[];
}

type MaskDrag = BrushDrag | LineDrag | RectDrag | TransformDrag | PanDrag | MarqueeDrag;

interface SelectionEditSession {
  kind: 'color' | 'size' | 'strength' | 'opacity';
  imageId: string;
  effectIds: string[];
  before: MaskEffect[];
  originals?: Array<{ id: string; color: string; hadColor: boolean }>;
  changed: boolean;
}

interface FileSystemEntryLike {
  isFile: boolean;
  isDirectory: boolean;
  name: string;
  file?: (cb: (file: File) => void, err?: () => void) => void;
  createReader?: () => {
    readEntries: (
      cb: (entries: FileSystemEntryLike[]) => void,
      err?: () => void
    ) => void;
  };
}

function filePath(file: File): string {
  const candidate = file as MaskInputFile & {
    webkitRelativePath?: string;
    _relativePath?: string;
  };
  return (
    candidate.maskRelativePath ||
    candidate.webkitRelativePath ||
    candidate._relativePath ||
    candidate.name ||
    ''
  );
}

function fileSource(file: File): MaskSourceInfo | null {
  const candidate = file as MaskInputFile & {
    latentForgeSource?: MaskSourceInfo;
  };
  const source = candidate.maskSource || candidate.latentForgeSource;
  return source ? { ...source } : null;
}

function fileEffects(file: File): MaskEffect[] {
  const candidate = file as MaskInputFile;
  return restoredEffects(candidate.maskEffects || []);
}

function fileKey(file: File): string {
  const source = fileSource(file);
  if (source?.assetId) {
    return `latent-forge|${source.workspaceId || 'default'}|${source.assetId}`;
  }
  return `${filePath(file)}|${file.size}|${file.lastModified}`;
}

function readClipboardFiles(clipboardData: DataTransfer | null): File[] {
  const fromItems = Array.from(clipboardData?.items || [])
    .filter((item) => item.kind === 'file' && item.type.startsWith('image/'))
    .map((item) => item.getAsFile())
    .filter((file): file is File => Boolean(file));
  if (fromItems.length > 0) return fromItems;
  return Array.from(clipboardData?.files || []).filter(isImageFile);
}

function hasFilePayload(event: DragEvent): boolean {
  const types = event.dataTransfer?.types;
  return Boolean(types && Array.from(types).includes('Files'));
}

function readEntry(entry: FileSystemEntryLike | null, path = ''): Promise<File[]> {
  return new Promise((resolve) => {
    if (!entry) {
      resolve([]);
      return;
    }
    if (entry.isFile && entry.file) {
      entry.file(
        (file) => {
          try {
            (file as MaskInputFile).maskRelativePath = `${path}${file.name}`;
          } catch {
            // File may be non-extensible in some environments.
          }
          resolve([file]);
        },
        () => resolve([])
      );
      return;
    }
    if (entry.isDirectory && entry.createReader) {
      const reader = entry.createReader();
      const collected: File[] = [];
      const readBatch = () => {
        reader.readEntries(
          async (entries) => {
            if (entries.length === 0) {
              resolve(collected);
              return;
            }
            for (const child of entries) {
              const files = await readEntry(child, `${path}${entry.name}/`);
              collected.push(...files);
            }
            readBatch();
          },
          () => resolve(collected)
        );
      };
      readBatch();
      return;
    }
    resolve([]);
  });
}

async function filesFromDrop(dataTransfer: DataTransfer | null): Promise<File[]> {
  const entries: FileSystemEntryLike[] = [];
  if (dataTransfer?.items) {
    for (const item of Array.from(dataTransfer.items)) {
      const entry = (
        item as DataTransferItem & {
          webkitGetAsEntry?: () => FileSystemEntryLike | null;
        }
      ).webkitGetAsEntry?.();
      if (entry) entries.push(entry);
    }
  }
  if (entries.length > 0) {
    const files: File[] = [];
    for (const entry of entries) {
      const found = await readEntry(entry);
      files.push(...found);
    }
    if (files.length > 0) return files;
  }
  return Array.from(dataTransfer?.files || []);
}

function singleUploadKey(
  workspaceId: string | null,
  targetCollectionId: string,
  format: MaskFormat,
  itemId: string
): string {
  return `${workspaceId || 'default'}|${targetCollectionId}|${format}|${itemId}`;
}

function isUploadTargetCollection(collection: CollectionItem): boolean {
  return (
    !collection.trashed &&
    collection.datasetType !== 'annotation' &&
    !(collection.sourceCollectionIds && collection.sourceCollectionIds.length > 0)
  );
}

function isImportSourceCollection(collection: CollectionItem): boolean {
  return !collection.trashed && collection.datasetType !== 'annotation';
}

export class MaskDeskController {
  state: MaskDeskState;
  version = 0;

  private host: MaskDeskHost;
  private activeWorkspaceId: string | null;
  private listener: (() => void) | null = null;
  private dom: MaskDeskDomRefs | null = null;
  private editorCtx: CanvasRenderingContext2D | null = null;
  private overlayCtx: CanvasRenderingContext2D | null = null;
  private persistence: MaskDeskPersistence | null = null;
  private resizeObserver: ResizeObserver | null = null;
  private resizeFrame = 0;
  private drag: MaskDrag | null = null;
  private viewZoom = 1;
  private viewPanX = 0;
  private viewPanY = 0;
  private spacePressed = false;
  private colorEditSession: SelectionEditSession | null = null;
  private toastTimer = 0;
  private hintTimer = 0;
  private disposeTimer = 0;
  private dragDepth = 0;
  private started = false;
  private restoring: Promise<void> | null = null;
  private lastSeedNonce: number | null = null;
  private pendingSeed: MaskDeskSeedValue | null = null;
  private messageSeq = 0;
  private persistenceEnabled = true;
  private allowFileImport = true;
  private unsubscribeSettings: (() => void) | null = null;

  constructor(host: MaskDeskHost, options: MaskDeskControllerOptions = {}) {
    this.host = host;
    this.activeWorkspaceId = host.workspaceId;
    this.persistenceEnabled = options.persistence !== false;
    this.allowFileImport = options.allowFileImport !== false;
    const initialSettings = loadMaskToolSettings();
    this.state = {
      images: [],
      selectedId: null,
      mode: initialSettings.mode,
      tool: initialSettings.tool,
      strengths: { ...initialSettings.strengths },
      brushSizes: { ...initialSettings.brushSizes },
      barWidth: initialSettings.barWidth,
      heartColor: initialSettings.heartColor,
      barColor: initialSettings.barColor,
      randomColorModes: { ...initialSettings.randomColorModes },
      lastRandomHues: { heart: null, bar: null },
      format: 'image/png',
      hoverEffectId: null,
      selectedEffectId: null,
      selectedEffectIds: [],
      pointer: { cssX: 0, cssY: 0, inside: false, hasPosition: false },
      brushControlActive: false,
      surface: { width: 0, height: 0, dpr: 1 },
      view: { x: 0, y: 0, width: 0, height: 0, scale: 1 },
      exporting: false,
      copying: false,
      packingProgress: null,
      dragging: false,
      dragOverlay: false,
      selectionHint: { text: '', visible: false },
      toast: { message: '', error: false, visible: false, seq: 0 },
      persistenceWarning: null,
      importModal: {
        open: false,
        collectionId: '',
        importing: false,
        status: {
          text: '只能读取当前工作区，不会修改来源集合或原资产。',
          tone: 'normal',
        },
      },
      exportModal: {
        open: false,
        targetCollectionId: '',
        targetTouched: false,
        parentId: null,
        collectionName: '',
        datasetType: 'normal',
        exporting: false,
        progressVisible: false,
        progressText: '',
        progressPercent: 0,
        status: { text: '', tone: 'normal' },
        resultKind: null,
        lastSingleKey: null,
        singleUploads: new Map(),
        singleFailure: null,
        exportRun: null,
        lastExportScope: null,
      },
    };
  }

  // -- lifecycle -----------------------------------------------------------

  subscribe = (listener: () => void): (() => void) => {
    this.listener = listener;
    return () => {
      if (this.listener === listener) this.listener = null;
    };
  };

  private emit(): void {
    this.version += 1;
    try {
      this.listener?.();
    } catch {
      // A listener error must never break canvas interaction.
    }
  }

  updateHost(host: MaskDeskHost): void {
    const workspaceChanged = host.workspaceId !== this.activeWorkspaceId;
    this.host = host;
    if (workspaceChanged) {
      this.activeWorkspaceId = host.workspaceId;
      this.resetForWorkspace(host.workspaceId);
    }
  }

  private resetForWorkspace(workspaceId: string | null): void {
    if (this.toastTimer) window.clearTimeout(this.toastTimer);
    if (this.hintTimer) window.clearTimeout(this.hintTimer);
    this.colorEditSession = null;
    this.drag = null;
    this.dragDepth = 0;
    this.resetViewport();
    this.lastSeedNonce = null;
    this.pendingSeed = null;
    this.state.images.forEach((item) => {
      try {
        URL.revokeObjectURL(item.url);
      } catch {
        // ignore
      }
    });
    this.state.images = [];
    this.state.selectedId = null;
    this.state.hoverEffectId = null;
    this.clearSelectionState();
    this.applyToolSettings(loadMaskToolSettings());
    this.state.dragging = false;
    this.state.dragOverlay = false;
    this.state.exporting = false;
    this.state.copying = false;
    this.state.packingProgress = null;
    this.state.selectionHint = { text: '', visible: false };
    this.state.persistenceWarning = null;
    this.state.toast = { message: '', error: false, visible: false, seq: 0 };
    this.state.importModal = {
      open: false,
      collectionId: '',
      importing: false,
      status: {
        text: '只能读取当前工作区，不会修改来源集合或原资产。',
        tone: 'normal',
      },
    };
    this.state.exportModal = {
      open: false,
      targetCollectionId: '',
      targetTouched: false,
      parentId: null,
      collectionName: '',
      datasetType: 'normal',
      exporting: false,
      progressVisible: false,
      progressText: '',
      progressPercent: 0,
      status: { text: '', tone: 'normal' },
      resultKind: null,
      lastSingleKey: null,
      singleUploads: new Map(),
      singleFailure: null,
      exportRun: null,
      lastExportScope: null,
    };
    if (this.persistence) {
      try {
        void this.persistence.flush();
      } catch {
        // ignore
      }
      this.persistence.dispose();
      this.persistence = null;
    }
    this.restoring = null;
    if (this.started) {
      this.started = false;
      this.start();
    } else {
      this.renderBase();
      this.renderOverlay();
      this.emit();
    }
    void workspaceId;
  }

  attach(dom: MaskDeskDomRefs): () => void {
    this.detachDom();
    this.dom = dom;
    this.editorCtx = dom.editorCanvas?.getContext('2d') ?? null;
    this.overlayCtx = dom.overlayCanvas?.getContext('2d') ?? null;
    if (this.disposeTimer) {
      window.clearTimeout(this.disposeTimer);
      this.disposeTimer = 0;
    }

    const overlay = dom.overlayCanvas;
    if (overlay) {
      overlay.addEventListener('pointerdown', this.onPointerDown);
      overlay.addEventListener('pointermove', this.onPointerMove);
      overlay.addEventListener('pointerup', this.onPointerUp);
      overlay.addEventListener('pointercancel', this.onPointerCancel);
      overlay.addEventListener('pointerleave', this.onPointerLeave);
      overlay.addEventListener('wheel', this.onWheel, { passive: false });
      overlay.addEventListener('mousedown', this.onMouseDown);
      overlay.addEventListener('contextmenu', this.onContextMenu);
    }
    dom.fileInput?.addEventListener('change', this.onFileInputChange);
    dom.folderInput?.addEventListener('change', this.onFolderInputChange);

    window.addEventListener('keydown', this.onWindowKeyDown, true);
    window.addEventListener('keyup', this.onWindowKeyUp, true);
    if (this.allowFileImport) {
      window.addEventListener('paste', this.onWindowPaste);
      window.addEventListener('dragenter', this.onDragEnter);
      window.addEventListener('dragover', this.onDragOver);
      window.addEventListener('dragleave', this.onDragLeave);
      window.addEventListener('drop', this.onDrop);
    }
    window.addEventListener('pointerup', this.onWindowPointerUp);
    window.addEventListener('pointercancel', this.onWindowPointerUp);
    window.addEventListener('blur', this.onWindowBlur);
    document.addEventListener('visibilitychange', this.onVisibilityChange);
    window.addEventListener('pagehide', this.onPageHide);

    if (dom.canvasFrame && typeof ResizeObserver !== 'undefined') {
      this.resizeObserver = new ResizeObserver(() => {
        if (this.resizeFrame) cancelAnimationFrame(this.resizeFrame);
        this.resizeFrame = requestAnimationFrame(() => {
          this.resizeFrame = 0;
          this.syncCanvasSize();
          this.renderBase();
          this.renderOverlay();
        });
      });
      this.resizeObserver.observe(dom.canvasFrame);
    }
    this.syncCanvasSize();
    this.renderBase();
    this.renderOverlay();
    return () => this.detachDom();
  }

  private detachDom(): void {
    if (this.resizeObserver) {
      this.resizeObserver.disconnect();
      this.resizeObserver = null;
    }
    if (this.resizeFrame) {
      cancelAnimationFrame(this.resizeFrame);
      this.resizeFrame = 0;
    }
    const dom = this.dom;
    if (dom) {
      const overlay = dom.overlayCanvas;
      if (overlay) {
        overlay.removeEventListener('pointerdown', this.onPointerDown);
        overlay.removeEventListener('pointermove', this.onPointerMove);
        overlay.removeEventListener('pointerup', this.onPointerUp);
        overlay.removeEventListener('pointercancel', this.onPointerCancel);
        overlay.removeEventListener('pointerleave', this.onPointerLeave);
        overlay.removeEventListener('wheel', this.onWheel);
        overlay.removeEventListener('mousedown', this.onMouseDown);
        overlay.removeEventListener('contextmenu', this.onContextMenu);
      }
      dom.fileInput?.removeEventListener('change', this.onFileInputChange);
      dom.folderInput?.removeEventListener('change', this.onFolderInputChange);
    }
    window.removeEventListener('keydown', this.onWindowKeyDown, true);
    window.removeEventListener('keyup', this.onWindowKeyUp, true);
    this.spacePressed = false;
    window.removeEventListener('paste', this.onWindowPaste);
    window.removeEventListener('dragenter', this.onDragEnter);
    window.removeEventListener('dragover', this.onDragOver);
    window.removeEventListener('dragleave', this.onDragLeave);
    window.removeEventListener('drop', this.onDrop);
    window.removeEventListener('pointerup', this.onWindowPointerUp);
    window.removeEventListener('pointercancel', this.onWindowPointerUp);
    window.removeEventListener('blur', this.onWindowBlur);
    document.removeEventListener('visibilitychange', this.onVisibilityChange);
    window.removeEventListener('pagehide', this.onPageHide);
    this.dom = null;
    this.editorCtx = null;
    this.overlayCtx = null;
  }

  start(): void {
    if (this.started) return;
    this.started = true;
    if (this.disposeTimer) {
      window.clearTimeout(this.disposeTimer);
      this.disposeTimer = 0;
    }
    this.ensurePersistence();
    if (!this.unsubscribeSettings) {
      this.unsubscribeSettings = subscribeMaskToolSettings((settings, origin) => {
        if (origin === this || !this.started) return;
        const modeChanged = this.state.mode !== settings.mode;
        this.applyToolSettings(settings);
        if (modeChanged) {
          this.state.brushControlActive = false;
          this.setCanvasCursor('');
        }
        this.renderOverlay();
        this.emit();
      });
    }
    if (this.persistenceEnabled) {
      this.restoring = this.restorePersistedWorkspace();
      if (this.pendingSeed) {
        const seed = this.pendingSeed;
        this.pendingSeed = null;
        void this.handleSeed(seed);
      }
    }
  }

  stop(): void {
    if (this.unsubscribeSettings) {
      this.unsubscribeSettings();
      this.unsubscribeSettings = null;
    }
    if (!this.started) {
      this.detachDom();
      return;
    }
    this.started = false;
    this.drag = null;
    this.state.dragging = false;
    this.dom?.canvasFrame?.classList.remove('is-dragging');
    this.detachDom();
    if (this.toastTimer) {
      window.clearTimeout(this.toastTimer);
      this.toastTimer = 0;
    }
    if (this.hintTimer) {
      window.clearTimeout(this.hintTimer);
      this.hintTimer = 0;
    }
    const persistence = this.persistence;
    this.persistence = null;
    if (persistence) {
      void persistence.flush().finally(() => {
        persistence.dispose();
      });
    }
    if (this.disposeTimer) window.clearTimeout(this.disposeTimer);
    this.disposeTimer = window.setTimeout(() => {
      this.disposeTimer = 0;
      if (this.started) return;
      this.state.images.forEach((item) => {
        try {
          URL.revokeObjectURL(item.url);
        } catch {
          // ignore
        }
      });
    }, 1500);
  }

  handleSeed(seed: MaskDeskSeedValue | null | undefined): void {
    if (!seed) return;
    if (this.lastSeedNonce === seed.nonce) return;
    if (!this.started) {
      this.pendingSeed = seed;
      return;
    }
    this.lastSeedNonce = seed.nonce;
    void (async () => {
      try {
        await this.restoring?.catch(() => undefined);
      } catch {
        // ignore
      }
      let imported = 0;
      if (seed.collectionId) {
        const added = await this.importWorkspaceCollection(seed.collectionId, {
          silent: true,
        });
        imported += added;
      }
      if (seed.assetIds && seed.assetIds.length > 0) {
        const added = await this.importWorkspaceAssets(seed.assetIds, {
          silent: true,
        });
        imported += added;
      }
      if (imported > 0) {
        this.toast(`已从工作区读取 ${imported} 张图片`);
      }
    })();
  }

  // -- host helpers --------------------------------------------------------

  private ensurePersistence(): void {
    if (!this.persistenceEnabled || this.persistence) return;
    this.persistence = new MaskDeskPersistence(
      this.host.workspaceId,
      (error) => {
        const message = persistenceErrorMessage(error);
        this.state.persistenceWarning = message;
        this.toast(message, true);
        this.emit();
      }
    );
  }

  private snapshot(): PersistedSnapshot {
    return {
      order: this.state.images.map((item) => item.id),
      selectedId: this.state.selectedId,
    };
  }

  private toast(message: string, error = false): void {
    if (this.toastTimer) window.clearTimeout(this.toastTimer);
    this.messageSeq += 1;
    this.state.toast = {
      message,
      error,
      visible: true,
      seq: this.messageSeq,
    };
    this.toastTimer = window.setTimeout(
      () => {
        this.toastTimer = 0;
        this.state.toast = { ...this.state.toast, visible: false };
        this.emit();
      },
      error ? 4200 : 2600
    );
    this.emit();
  }

  private setModalStatus(
    modal: 'import' | 'export',
    text: string,
    tone: MaskStatusTone = 'normal'
  ): void {
    if (modal === 'import') {
      this.state.importModal.status = { text, tone };
    } else {
      this.state.exportModal.status = { text, tone };
    }
    this.emit();
  }

  // -- image list / loading ------------------------------------------------

  /**
   * Load one workspace asset with its base pixels and editable mask effects for
   * the inline AssetEditor mask mode (no IndexedDB persistence or queue import).
   */
  async loadEmbeddedAsset(
    asset: MediaAsset,
    baseBlob: Blob,
    contentType: string,
    effects: MaskEffect[] = []
  ): Promise<MaskImageItem | null> {
    this.finishColorEdit();
    this.drag = null;
    this.state.dragging = false;
    this.clearSelectionState();
    this.state.hoverEffectId = null;
    this.resetViewport();
    this.state.images.forEach((item) => {
      try {
        URL.revokeObjectURL(item.url);
      } catch {
        // ignore
      }
    });
    this.state.images = [];
    this.state.selectedId = null;

    const title = asset.title || `${asset.id}.png`;
    const filename = ensureImageFilename(title, contentType);
    const type =
      contentType && contentType !== 'application/octet-stream'
        ? contentType
        : imageMimeForFilename(filename);
    const file = new File([baseBlob], filename, {
      type,
      lastModified: Number(asset.createdAt) || Date.now(),
    }) as MaskInputFile;
    const source = this.findAssetSource(asset);
    try {
      file.maskSource = source;
      file.maskRelativePath = `${source.collectionPath || '根'}/${filename}`;
    } catch {
      // ignore
    }
    const url = URL.createObjectURL(file);
    const item: MaskImageItem = {
      id: uid('image'),
      key: fileKey(file),
      name: filename,
      path: filePath(file),
      file,
      url,
      size: file.size,
      width: 0,
      height: 0,
      loaded: false,
      img: null,
      source,
      effects: restoredEffects(effects),
      history: { past: [], future: [] },
      order: 1,
    };
    this.state.images = [item];
    this.state.selectedId = item.id;
    this.emit();
    const loaded = await this.loadImage(item);
    if (!loaded) return null;
    this.renderBase();
    this.renderOverlay();
    this.emit();
    return item;
  }


  getSelectedImage(): MaskImageItem | null {
    return (
      this.state.images.find((item) => item.id === this.state.selectedId) || null
    );
  }

  getSelectedEffects(item = this.getSelectedImage()): MaskEffect[] {
    if (!item || this.state.mode !== 'cursor') return [];
    const byId = new Map(item.effects.map((effect) => [effect.id, effect]));
    const seen = new Set<string>();
    const selected: MaskEffect[] = [];
    for (const id of this.state.selectedEffectIds) {
      if (seen.has(id)) continue;
      const effect = byId.get(id);
      if (!effect || !isEditableEffect(effect)) continue;
      seen.add(id);
      selected.push(effect);
    }
    return selected;
  }

  getSelectedEffect(item = this.getSelectedImage()): MaskEffect | null {
    const selected = this.getSelectedEffects(item);
    if (selected.length === 0) return null;
    return (
      selected.find((effect) => effect.id === this.state.selectedEffectId) ||
      selected[selected.length - 1]
    );
  }

  getSelectedColorableEffects(
    item = this.getSelectedImage()
  ): MaskEffect[] {
    return this.getSelectedEffects(item).filter(isColorableEffect);
  }

  getSelectedColorableEffect(item = this.getSelectedImage()): MaskEffect | null {
    const selected = this.getSelectedColorableEffects(item);
    if (selected.length === 0) return null;
    return (
      selected.find((effect) => effect.id === this.state.selectedEffectId) ||
      selected[0]
    );
  }

  getSelectedSizeEffects(item = this.getSelectedImage()): MaskEffect[] {
    return this.getSelectedEffects(item).filter(
      (effect) =>
        (effect.type === 'bar' && effect.mode === 'line') ||
        isBrushEffect(effect)
    );
  }

  getSelectedStrengthEffects(item = this.getSelectedImage()): MaskEffect[] {
    return this.getSelectedEffects(item).filter(
      (effect) => Boolean(TOOLS[effect.type]?.showStrength)
    );
  }

  getSelectedOpacityEffects(item = this.getSelectedImage()): MaskEffect[] {
    return this.getSelectedEffects(item).filter(supportsEffectOpacity);
  }

  getSelectedOpacity(item = this.getSelectedImage()): number | null {
    const effects = this.getSelectedOpacityEffects(item);
    if (effects.length === 0) return null;
    const primary =
      effects.find((effect) => effect.id === this.state.selectedEffectId) ||
      effects[effects.length - 1];
    return Math.round(
      clamp(Number(primary.opacity ?? 100), MOSAIC_OPACITY_MIN, MOSAIC_OPACITY_MAX)
    );
  }

  private selectionEffectSizePx(
    effect: MaskEffect,
    view = this.state.view
  ): number {
    const width = Math.max(1, view.width);
    if (effect.type === 'bar' && effect.mode === 'line') {
      const scaleY =
        Number.isFinite(effect.transform?.scaleY) &&
        (effect.transform?.scaleY ?? 0) > 0
          ? effect.transform!.scaleY!
          : 1;
      return Math.max(1, Math.round((effect.width ?? 0) * width * scaleY));
    }
    if (isBrushEffect(effect)) {
      const scaleX =
        Number.isFinite(effect.transform?.scaleX) &&
        (effect.transform?.scaleX ?? 0) > 0
          ? effect.transform!.scaleX!
          : 1;
      const scaleY =
        Number.isFinite(effect.transform?.scaleY) &&
        (effect.transform?.scaleY ?? 0) > 0
          ? effect.transform!.scaleY!
          : 1;
      const scale = Math.max(0.05, (scaleX + scaleY) / 2);
      return Math.max(
        1,
        Math.round((effect.radius ?? 0) * 2 * width * scale)
      );
    }
    return 0;
  }

  getSelectedBrushSize(item = this.getSelectedImage()): number | null {
    const effects = this.getSelectedSizeEffects(item);
    if (effects.length === 0) return null;
    const primary =
      effects.find((effect) => effect.id === this.state.selectedEffectId) ||
      effects[effects.length - 1];
    return this.selectionEffectSizePx(primary);
  }

  getSelectedStrength(item = this.getSelectedImage()): number | null {
    const effects = this.getSelectedStrengthEffects(item);
    if (effects.length === 0) return null;
    const primary =
      effects.find((effect) => effect.id === this.state.selectedEffectId) ||
      effects[effects.length - 1];
    return Math.round(primary.strength ?? 0);
  }

  supportsColorTool(): boolean {
    const selected = this.getSelectedEffects();
    if (selected.length > 0) return this.getSelectedColorableEffects().length > 0;
    if (this.state.mode === 'cursor') return false;
    return isColorableType(this.state.tool);
  }

  private defaultColorForType(type: MaskToolId | string): string {
    return type === 'bar' ? this.state.barColor : this.state.heartColor;
  }

  getEffectColor(effect: MaskEffect | null | undefined): string {
    return normalizeHexColor(
      effect?.color || this.defaultColorForType(effect?.type || 'heart')
    );
  }

  getCurrentStickerColor(): string {
    const selected = this.getSelectedColorableEffect();
    return selected
      ? this.getEffectColor(selected)
      : this.defaultColorForType(this.state.tool);
  }

  getReadyCount(): number {
    return this.state.images.filter((item) => item.loaded).length;
  }

  getTotalRegionCount(): number {
    return this.state.images.reduce((sum, item) => sum + item.effects.length, 0);
  }

  private nextOrder(): number {
    return (
      this.state.images.reduce(
        (highest, item) =>
          Math.max(highest, Number.isFinite(item.order) ? item.order : 0),
        0
      ) + 1
    );
  }

  selectImage(
    id: string,
    options: { scroll?: boolean; persist?: boolean } = {}
  ): void {
    if (!this.state.images.some((item) => item.id === id)) return;
    const selectionChanged = this.state.selectedId !== id;
    this.finishColorEdit();
    this.state.selectedId = id;
    if (selectionChanged) this.resetViewport();
    this.state.hoverEffectId = null;
    this.clearSelectionState();
    this.drag = null;
    this.resetBrushPointer();
    if (this.dom?.canvasFrame) {
      this.dom.canvasFrame.classList.remove('is-dragging');
    }
    this.setCanvasCursor('');
    this.emit();
    this.renderBase();
    this.renderOverlay();
    this.showSelectionHint();
    if (options.scroll !== false) this.scrollSelectedCardIntoView();
    if (options.persist !== false) this.scheduleWorkspaceSave();
  }

  private scrollSelectedCardIntoView(): void {
    if (!this.state.selectedId || !this.dom?.root) return;
    const selectedId = this.state.selectedId;
    requestAnimationFrame(() => {
      const root = this.dom?.root;
      if (!root) return;
      const card = root.querySelector(
        `[data-image-id="${selectedId.replace(/"/g, '\\"')}"]`
      ) as HTMLElement | null;
      const list = root.querySelector('.mask-image-list') as HTMLElement | null;
      if (!card || !list) return;
      const listRect = list.getBoundingClientRect();
      const cardRect = card.getBoundingClientRect();
      let left = list.scrollLeft;
      let top = list.scrollTop;
      if (cardRect.left < listRect.left) left += cardRect.left - listRect.left - 8;
      else if (cardRect.right > listRect.right) left += cardRect.right - listRect.right + 8;
      if (cardRect.top < listRect.top) top += cardRect.top - listRect.top - 8;
      else if (cardRect.bottom > listRect.bottom) top += cardRect.bottom - listRect.bottom + 8;
      list.scrollTo({ left, top, behavior: 'smooth' });
    });
  }

  addFileList(files: FileList | File[] | null | undefined, options?: {
    selectFirst?: boolean;
    message?: string;
  }): MaskImageItem[] {
    return this.addFiles(files ? Array.from(files) : [], options);
  }

  addFiles(
    fileList: File[],
    options: { selectFirst?: boolean; message?: string } = {}
  ): MaskImageItem[] {
    const incoming = Array.from(fileList || []).filter(isImageFile);
    if (incoming.length === 0) {
      this.toast('没有找到可读取的图片文件', true);
      return [];
    }
    const existing = new Set(this.state.images.map((item) => item.key));
    const accepted: MaskImageItem[] = [];
    let order = this.nextOrder();

    incoming
      .sort((a, b) => naturalCompare(filePath(a), filePath(b)))
      .forEach((file) => {
        const key = fileKey(file);
        if (existing.has(key)) return;
        existing.add(key);
        const url = URL.createObjectURL(file);
        const source = fileSource(file);
        const restored = fileEffects(file);
        const item: MaskImageItem = {
          id: uid('image'),
          key,
          name: file.name || '剪贴板图片.png',
          path: filePath(file),
          file,
          url,
          size: file.size,
          width: 0,
          height: 0,
          loaded: false,
          img: null,
          source,
          effects: restored,
          history: { past: [], future: [] },
          order,
        };
        order += 1;
        accepted.push(item);
        this.state.images.push(item);
      });

    if (accepted.length === 0) {
      this.toast('这些图片已经在队列里了');
      return [];
    }

    this.ensurePersistence();
    if (options.selectFirst !== false) {
      this.selectImage(accepted[0].id, { persist: false });
    } else {
      this.emit();
    }
    const persistence = this.persistence;
    if (persistence) {
      void persistence.persistImages(
        accepted.map((item) => ({
          id: item.id,
          key: item.key,
          name: item.name,
          path: item.path,
          file: item.file,
          source: item.source,
          order: item.order,
          effects: cloneEffects(item.effects),
        })),
        this.snapshot()
      );
    }
    accepted.forEach((item) => {
      void this.loadImage(item);
    });
    this.toast(options.message || `已加入 ${accepted.length} 张图片`);
    return accepted;
  }

  private loadImage(
    item: MaskImageItem,
    options: { restored?: boolean } = {}
  ): Promise<boolean> {
    return new Promise((resolve) => {
      const image = new Image();
      image.decoding = 'async';
      image.onload = () => {
        item.img = image;
        item.width = image.naturalWidth || image.width || 0;
        item.height = image.naturalHeight || image.height || 0;
        item.loaded = item.width > 0 && item.height > 0;
        this.emit();
        if (this.state.selectedId === item.id) {
          this.renderBase();
          this.renderOverlay();
          this.showSelectionHint();
        }
        resolve(item.loaded);
      };
      image.onerror = () => {
        this.toast(
          options.restored
            ? `无法恢复「${item.name}」，已跳过这张图片`
            : `无法读取「${item.name}」，浏览器可能不支持这种格式`,
          true
        );
        this.removeImage(item.id, false);
        resolve(false);
      };
      image.src = item.url;
    });
  }

  removeImage(id: string, ask = true): void {
    const index = this.state.images.findIndex((item) => item.id === id);
    if (index < 0) return;
    const item = this.state.images[index];
    if (
      ask &&
      item.effects.length > 0 &&
      !window.confirm(`移除「${item.name}」和它的 ${item.effects.length} 处打码记录？`)
    ) {
      return;
    }
    try {
      URL.revokeObjectURL(item.url);
    } catch {
      // ignore
    }
    this.state.images.splice(index, 1);
    if (this.state.selectedId === id) {
      const next =
        this.state.images[Math.min(index, this.state.images.length - 1)] || null;
      this.state.selectedId = next ? next.id : null;
      this.resetBrushPointer();
    }
    this.state.hoverEffectId = null;
    this.clearSelectionState();
    this.drag = null;
    this.state.dragging = false;
    this.setCanvasCursor('');
    this.emit();
    this.renderBase();
    this.renderOverlay();
    this.showSelectionHint();
    this.ensurePersistence();
    void this.persistence?.persistRemoved(id, this.snapshot());
  }

  clearAllImages(): void {
    if (this.state.images.length === 0) return;
    if (
      !window.confirm(
        `清空全部 ${this.state.images.length} 张图片？这也会删除所有打码记录和本机保存的数据。`
      )
    ) {
      return;
    }
    this.finishColorEdit();
    if (this.toastTimer) {
      window.clearTimeout(this.toastTimer);
      this.toastTimer = 0;
    }
    this.state.images.forEach((item) => {
      try {
        URL.revokeObjectURL(item.url);
      } catch {
        // ignore
      }
    });
    this.state.images = [];
    this.state.selectedId = null;
    this.state.exportModal.exportRun = null;
    this.state.exportModal.resultKind = null;
    this.state.exportModal.singleFailure = null;
    this.state.exportModal.lastSingleKey = null;
    this.state.exportModal.singleUploads = new Map();
    this.drag = null;
    this.state.dragging = false;
    this.state.hoverEffectId = null;
    this.clearSelectionState();
    this.resetBrushPointer();
    this.setCanvasCursor('');
    this.emit();
    this.renderBase();
    this.renderOverlay();
    this.ensurePersistence();
    void this.persistence?.clear().then((result) => {
      if (result.ok) {
        this.toast('图片队列和本机保存的数据已清空');
      } else {
        this.toast(
          '图片队列已清空，但本机保存的数据未能删除；请检查浏览器存储权限。',
          true
        );
      }
    });
  }

  private async restorePersistedWorkspace(): Promise<void> {
    this.ensurePersistence();
    const persistence = this.persistence;
    if (!persistence) return;
    const restoreTokenWorkspace = this.activeWorkspaceId;
    const result = await persistence.restore();
    if (
      this.activeWorkspaceId !== restoreTokenWorkspace ||
      !this.started ||
      this.persistence !== persistence
    ) {
      return;
    }

    const existingItems = this.state.images.slice();
    const existingIds = new Set(existingItems.map((item) => item.id));
    const existingKeys = new Set(existingItems.map((item) => item.key));
    const demosByName = new Map(demoFiles().map((file) => [file.name, file]));
    const repairedDemoIds = new Set<string>();
    const restoredItems: MaskImageItem[] = [];
    for (const record of result.records) {
      const recordedType = String(
        record.type || record.blob.type || ''
      ).toLowerCase();
      // An older experimental export baked demo SVGs into PNG blobs while
      // keeping the .svg filename; restore the pristine built-in demo.
      const staleDemo =
        /\.svg$/i.test(record.name) && !recordedType.includes('svg')
          ? demosByName.get(record.name) || null
          : null;
      let file: File;
      try {
        file = staleDemo
          ? new File([staleDemo], staleDemo.name, {
              type: staleDemo.type || 'image/svg+xml',
              lastModified: staleDemo.lastModified,
            })
          : new File([record.blob], record.name, {
              type: record.type || record.blob.type || 'application/octet-stream',
              lastModified: record.lastModified,
            });
      } catch {
        continue;
      }
      if (record.path && record.path !== record.name) {
        try {
          (file as MaskInputFile).maskRelativePath = record.path;
        } catch {
          // ignore
        }
      }
      const source = record.source ? { ...record.source } : null;
      if (source) {
        try {
          (file as MaskInputFile).maskSource = { ...source };
        } catch {
          // ignore
        }
      }
      const url = URL.createObjectURL(file);
      const item: MaskImageItem = {
        id: record.id,
        key: record.key || fileKey(file),
        name: record.name,
        path: record.path,
        file,
        url,
        size: file.size,
        width: 0,
        height: 0,
        loaded: false,
        img: null,
        source,
        effects: restoredEffects(record.effects),
        history: { past: [], future: [] },
        order: record.order,
      };
      if (staleDemo) repairedDemoIds.add(item.id);
      if (existingIds.has(item.id) || existingKeys.has(item.key)) {
        URL.revokeObjectURL(item.url);
        continue;
      }
      existingIds.add(item.id);
      existingKeys.add(item.key);
      restoredItems.push(item);
    }

    if (restoredItems.length === 0) {
      if (result.invalidCount > 0) {
        this.toast(
          `已跳过 ${result.invalidCount} 条损坏或缺失的本地记录`,
          true
        );
      }
      return;
    }

    const liveSelected =
      this.state.selectedId && existingIds.has(this.state.selectedId)
        ? this.state.selectedId
        : null;
    const storedSelected =
      result.selectedId &&
      restoredItems.some((item) => item.id === result.selectedId)
        ? result.selectedId
        : null;
    this.state.images = restoredItems.concat(existingItems);
    this.state.selectedId =
      liveSelected || storedSelected || this.state.images[0]?.id || null;
    this.emit();
    if (repairedDemoIds.size > 0 && this.persistence) {
      const repairedItems = restoredItems.filter((item) =>
        repairedDemoIds.has(item.id)
      );
      void this.persistence.persistImages(
        repairedItems.map((item) => ({
          id: item.id,
          key: item.key,
          name: item.name,
          path: item.path,
          file: item.file,
          source: item.source,
          order: item.order,
          effects: cloneEffects(item.effects),
        })),
        this.snapshot()
      );
    }
    if (this.state.selectedId) {
      this.selectImage(this.state.selectedId, { scroll: false });
    } else {
      this.renderBase();
      this.renderOverlay();
    }
    restoredItems.forEach((item) => {
      void this.loadImage(item, { restored: true });
    });

    if (result.invalidCount > 0) {
      this.toast(
        `已恢复 ${restoredItems.length} 张图片，跳过 ${result.invalidCount} 条损坏或缺失的本地记录`,
        true
      );
    } else {
      const regions = restoredItems.reduce(
        (sum, item) => sum + item.effects.length,
        0
      );
      const repairedNote =
        repairedDemoIds.size > 0
          ? `；已重置 ${repairedDemoIds.size} 张受旧版导出影响的示例图，请重新打码`
          : '';
      this.toast(
        (regions > 0
          ? `已恢复 ${restoredItems.length} 张图片和 ${regions} 处打码记录`
          : `已恢复 ${restoredItems.length} 张图片`) + repairedNote
      );
    }
  }

  // -- persistence schedule ------------------------------------------------

  private scheduleWorkspaceSave(): void {
    this.ensurePersistence();
    this.persistence?.scheduleWorkspace(this.snapshot());
  }

  private scheduleEffectSave(item: MaskImageItem): void {
    this.ensurePersistence();
    this.persistence?.scheduleEffects([
      { id: item.id, effects: cloneEffects(item.effects) },
    ]);
  }

  // -- color / tool controls ----------------------------------------------

  private beginSelectionEdit(
    item: MaskImageItem,
    kind: SelectionEditSession['kind'],
    effects: MaskEffect[]
  ): SelectionEditSession {
    return {
      kind,
      imageId: item.id,
      effectIds: effects.map((effect) => effect.id),
      before: cloneEffects(item.effects),
      originals:
        kind === 'color'
          ? effects.map((effect) => ({
              id: effect.id,
              color: this.getEffectColor(effect),
              hadColor: Object.prototype.hasOwnProperty.call(effect, 'color'),
            }))
          : undefined,
      changed: false,
    };
  }

  private sessionMatchesEffects(
    session: SelectionEditSession | null,
    item: MaskImageItem,
    kind: SelectionEditSession['kind'],
    effects: MaskEffect[]
  ): session is SelectionEditSession {
    if (!session) return false;
    if (session.kind !== kind || session.imageId !== item.id) return false;
    if (session.effectIds.length !== effects.length) return false;
    return effects.every((effect, index) => session.effectIds[index] === effect.id);
  }

  finishColorEdit(): void {
    const session = this.colorEditSession;
    if (!session) return;
    this.colorEditSession = null;
    if (!session.changed) return;
    const item = this.state.images.find((entry) => entry.id === session.imageId);
    if (!item) return;
    this.pushHistory(item, session.before);
    this.scheduleEffectSave(item);
  }

  cancelColorEdit(): void {
    const session = this.colorEditSession;
    if (!session) return;
    this.colorEditSession = null;
    if (session.kind !== 'color' || !session.originals) return;
    const item = this.state.images.find((entry) => entry.id === session.imageId);
    if (!item) return;
    for (const original of session.originals) {
      const effect = item.effects.find((entry) => entry.id === original.id);
      if (!effect) continue;
      if (original.hadColor) effect.color = original.color;
      else delete effect.color;
    }
    this.refreshAfterColorChange(item);
  }

  private refreshAfterColorChange(item: MaskImageItem | null): void {
    if (!item || item.id !== this.state.selectedId) return;
    this.renderBase();
    this.renderOverlay();
    this.scheduleEffectSave(item);
    this.emit();
  }

  private applySelectedEffectColor(
    item: MaskImageItem,
    effects: MaskEffect[],
    color: string,
    coalesce: boolean
  ): void {
    if (effects.length === 0) return;
    const hasChange = effects.some(
      (effect) => this.getEffectColor(effect) !== color
    );
    const reuseSession =
      coalesce && this.sessionMatchesEffects(this.colorEditSession, item, 'color', effects);
    if (!reuseSession) {
      this.finishColorEdit();
      if (!hasChange) {
        this.emit();
        return;
      }
      if (coalesce) {
        this.colorEditSession = this.beginSelectionEdit(item, 'color', effects);
      } else {
        this.pushHistory(item, cloneEffects(item.effects));
      }
    } else if (!hasChange) {
      this.emit();
      return;
    }
    for (const effect of effects) {
      if (this.getEffectColor(effect) !== color) effect.color = color;
    }
    if (this.colorEditSession) this.colorEditSession.changed = true;
    this.refreshAfterColorChange(item);
  }

  setActiveColor(
    color: string,
    options: { coalesce?: boolean } = {}
  ): void {
    const normalized = normalizeHexColor(color);
    const item = this.getSelectedImage();
    const selected = this.getSelectedColorableEffects(item);
    if (item && selected.length > 0) {
      this.applySelectedEffectColor(
        item,
        selected,
        normalized,
        Boolean(options.coalesce)
      );
      return;
    }
    if (this.getSelectedEffect() || this.state.mode === 'cursor') return;
    if (!isColorableType(this.state.tool)) return;
    this.finishColorEdit();
    if (this.state.tool === 'bar') this.state.barColor = normalized;
    else this.state.heartColor = normalized;
    this.state.randomColorModes[this.state.tool as 'heart' | 'bar'] = false;
    this.persistToolSettings();
    this.emit();
  }

  commitColorInput(): void {
    this.finishColorEdit();
  }

  toggleRandomColorMode(): void {
    if (this.getSelectedColorableEffect() || !this.supportsColorTool()) return;
    const colorTool = this.state.tool as 'heart' | 'bar';
    this.state.randomColorModes[colorTool] = !this.state.randomColorModes[colorTool];
    this.persistToolSettings();
    this.emit();
    this.toast(
      this.state.randomColorModes[colorTool]
        ? '每次绘制都会自动换一种颜色'
        : '已关闭每次随机颜色'
    );
  }

  private chooseEffectColor(tool: 'heart' | 'bar'): string {
    const colorKey = tool === 'bar' ? 'barColor' : 'heartColor';
    if (!this.state.randomColorModes[tool]) return this.state[colorKey];
    const generated = randomColor(this.state.lastRandomHues[tool]);
    this.state.lastRandomHues[tool] = generated.hue;
    const color = generated.hex;
    this.state[colorKey] = color;
    return color;
  }

  setTool(toolId: MaskToolId): void {
    if (!TOOLS[toolId]) return;
    if (this.state.mode === 'brush' && this.state.tool === toolId) return;
    this.finishColorEdit();
    this.cancelDrag();
    this.state.mode = 'brush';
    this.state.tool = toolId;
    this.clearSelectionState();
    this.state.hoverEffectId = null;
    this.state.brushControlActive = false;
    this.setCanvasCursor('');
    this.persistToolSettings();
    this.emit();
    this.renderOverlay();
    this.showSelectionHint();
  }

  /** Switch between brush painting and cursor adjustment (Photoshop B / V). */
  setMode(mode: MaskEditMode): void {
    if (this.state.mode === mode) return;
    this.finishColorEdit();
    this.cancelDrag();
    this.state.mode = mode;
    if (mode === 'brush') {
      this.clearSelectionState();
      this.state.hoverEffectId = null;
    }
    this.state.brushControlActive = false;
    this.setCanvasCursor('');
    this.persistToolSettings();
    this.emit();
    this.renderOverlay();
    this.showSelectionHint();
    if (mode === 'cursor') {
      const item = this.getSelectedImage();
      if (item && item.loaded && this.state.pointer.inside) {
        this.updatePointerHover(item, {
          cssX: this.state.pointer.cssX,
          cssY: this.state.pointer.cssY,
          inside: true,
        });
      }
    }
  }

  private applySelectedSize(
    item: MaskImageItem,
    effects: MaskEffect[],
    value: number
  ): void {
    const width = Math.max(1, this.state.view.width);
    const updates: Array<{ effect: MaskEffect; width?: number; radius?: number }> = [];
    for (const effect of effects) {
      if (effect.type === 'bar' && effect.mode === 'line') {
        const scaleY =
          Number.isFinite(effect.transform?.scaleY) &&
          (effect.transform?.scaleY ?? 0) > 0
            ? effect.transform!.scaleY!
            : 1;
        const nextWidth =
          clamp(value, BAR_WIDTH_MIN, BAR_WIDTH_MAX) / (width * scaleY);
        if (Math.abs((effect.width ?? 0) - nextWidth) > 0.00001) {
          updates.push({ effect, width: nextWidth });
        }
      } else if (isBrushEffect(effect)) {
        const scaleX =
          Number.isFinite(effect.transform?.scaleX) &&
          (effect.transform?.scaleX ?? 0) > 0
            ? effect.transform!.scaleX!
            : 1;
        const scaleY =
          Number.isFinite(effect.transform?.scaleY) &&
          (effect.transform?.scaleY ?? 0) > 0
            ? effect.transform!.scaleY!
            : 1;
        const scale = Math.max(0.05, (scaleX + scaleY) / 2);
        const nextRadius =
          clamp(value, BRUSH_SIZE_MIN, BRUSH_SIZE_MAX) / (2 * width * scale);
        if (Math.abs((effect.radius ?? 0) - nextRadius) > 0.00001) {
          updates.push({ effect, radius: nextRadius });
        }
      }
    }
    if (updates.length === 0) {
      this.emit();
      return;
    }
    if (!this.sessionMatchesEffects(this.colorEditSession, item, 'size', effects)) {
      this.finishColorEdit();
      this.colorEditSession = this.beginSelectionEdit(item, 'size', effects);
    }
    for (const update of updates) {
      if (update.width !== undefined) update.effect.width = update.width;
      if (update.radius !== undefined) update.effect.radius = update.radius;
    }
    this.colorEditSession.changed = true;
    this.renderBase();
    this.renderOverlay();
    this.scheduleEffectSave(item);
    this.emit();
  }

  private applySelectedStrength(
    item: MaskImageItem,
    effects: MaskEffect[],
    value: number
  ): void {
    const parsed = clamp(Math.round(Number(value) || 0), 10, 100);
    const changed = effects.filter(
      (effect) => Math.round(effect.strength ?? 0) !== parsed
    );
    if (changed.length === 0) {
      this.emit();
      return;
    }
    if (!this.sessionMatchesEffects(this.colorEditSession, item, 'strength', effects)) {
      this.finishColorEdit();
      this.colorEditSession = this.beginSelectionEdit(item, 'strength', effects);
    }
    for (const effect of changed) effect.strength = parsed;
    this.colorEditSession.changed = true;
    this.renderBase();
    this.renderOverlay();
    this.scheduleEffectSave(item);
    this.emit();
  }

  setStrength(value: number): void {
    const item = this.getSelectedImage();
    const selected = item ? this.getSelectedStrengthEffects(item) : [];
    if (item && selected.length > 0) {
      this.applySelectedStrength(item, selected, Number(value) || 0);
      return;
    }
    if (this.state.mode === 'cursor') return;
    const tool = TOOLS[this.state.tool];
    if (!tool) return;
    const parsed = clamp(Math.round(Number(value) || 0), 10, 100);
    this.state.strengths[this.state.tool] = parsed;
    this.persistToolSettings();
    this.emit();
  }

  private applySelectedOpacity(
    item: MaskImageItem,
    effects: MaskEffect[],
    value: number
  ): void {
    const parsed = clamp(
      Math.round(Number(value) || 0),
      MOSAIC_OPACITY_MIN,
      MOSAIC_OPACITY_MAX
    );
    const changed = effects.filter(
      (effect) => Math.round(Number(effect.opacity ?? 100)) !== parsed
    );
    if (changed.length === 0) {
      this.emit();
      return;
    }
    if (
      !this.sessionMatchesEffects(this.colorEditSession, item, 'opacity', effects)
    ) {
      this.finishColorEdit();
      this.colorEditSession = this.beginSelectionEdit(item, 'opacity', effects);
    }
    for (const effect of changed) {
      if (parsed === 100) delete effect.opacity;
      else effect.opacity = parsed;
    }
    this.colorEditSession.changed = true;
    this.renderBase();
    this.renderOverlay();
    this.scheduleEffectSave(item);
    this.emit();
  }

  setOpacity(value: number): void {
    const item = this.getSelectedImage();
    const selected = item ? this.getSelectedOpacityEffects(item) : [];
    if (!item || selected.length === 0) return;
    this.applySelectedOpacity(item, selected, Number(value) || 0);
  }

  setBrushSize(value: number): void {
    const item = this.getSelectedImage();
    const selected = item ? this.getSelectedSizeEffects(item) : [];
    if (item && selected.length > 0) {
      this.applySelectedSize(item, selected, Number(value) || 0);
      return;
    }
    if (this.state.mode === 'cursor') return;
    const tool = TOOLS[this.state.tool];
    if (!tool.brush && !tool.line) return;
    const min = tool.line ? BAR_WIDTH_MIN : BRUSH_SIZE_MIN;
    const max = tool.line ? BAR_WIDTH_MAX : BRUSH_SIZE_MAX;
    const parsed = clamp(Number(value) || min, min, max);
    if (tool.line) this.state.barWidth = parsed;
    else if (tool.brush) this.state.brushSizes[this.state.tool as 'mosaic' | 'blur' | 'eraser'] = parsed;
    this.persistToolSettings();
    this.emit();
    this.renderOverlay();
  }

  private applyToolSettings(settings: MaskToolSettings): void {
    this.state.mode = settings.mode;
    this.state.tool = settings.tool;
    this.state.strengths = { ...settings.strengths };
    this.state.brushSizes = { ...settings.brushSizes };
    this.state.barWidth = settings.barWidth;
    this.state.heartColor = settings.heartColor;
    this.state.barColor = settings.barColor;
    this.state.randomColorModes = { ...settings.randomColorModes };
  }

  private persistToolSettings(): void {
    saveMaskToolSettings(
      {
        mode: this.state.mode,
        tool: this.state.tool,
        strengths: this.state.strengths,
        brushSizes: this.state.brushSizes,
        barWidth: this.state.barWidth,
        heartColor: this.state.heartColor,
        barColor: this.state.barColor,
        randomColorModes: this.state.randomColorModes,
      },
      this
    );
  }

  setBrushControlActive(active: boolean): void {
    if (!active) this.finishColorEdit();
    if (this.state.brushControlActive === active) return;
    this.state.brushControlActive = active;
    this.renderOverlay();
  }

  setFormat(format: MaskFormat): void {
    if (this.state.format === format) return;
    this.state.format = format;
    this.emit();
  }

  // -- effects / history ---------------------------------------------------

  private updateToolHint(): void {
    this.showSelectionHint();
  }

  private showSelectionHint(): void {
    const item = this.getSelectedImage();
    if (this.hintTimer) window.clearTimeout(this.hintTimer);
    if (!item || !item.loaded || this.getSelectedEffect(item)) {
      this.hideSelectionHint();
      return;
    }
    this.state.selectionHint = {
      text:
        this.state.mode === 'cursor'
          ? '点击打码区域选中，Ctrl / ⌘ + 点击可多选'
          : TOOLS[this.state.tool].action,
      visible: true,
    };
    this.hintTimer = window.setTimeout(() => {
      this.hintTimer = 0;
      this.state.selectionHint = { ...this.state.selectionHint, visible: false };
      this.emit();
    }, 4200);
    this.emit();
  }

  private hideSelectionHint(): void {
    if (this.hintTimer) window.clearTimeout(this.hintTimer);
    this.hintTimer = 0;
    if (this.state.selectionHint.visible) {
      this.state.selectionHint = { ...this.state.selectionHint, visible: false };
      this.emit();
    }
  }

  setSelectedEffect(
    effectId: string,
    options: { additive?: boolean } = {}
  ): void {
    this.finishColorEdit();
    const item = this.getSelectedImage();
    const target = item?.effects.find(
      (effect) => effect.id === effectId && isEditableEffect(effect)
    );
    if (!item || !target) return;
    this.cancelDrag();
    this.state.mode = 'cursor';
    const currentIds = this.getSelectedEffects(item).map((effect) => effect.id);
    if (options.additive) {
      if (currentIds.includes(effectId)) {
        const nextIds = currentIds.filter((id) => id !== effectId);
        this.state.selectedEffectIds = nextIds;
        this.state.selectedEffectId =
          this.state.selectedEffectId === effectId
            ? nextIds[nextIds.length - 1] || null
            : this.state.selectedEffectId;
        if (!nextIds.length) this.state.selectedEffectId = null;
      } else {
        this.state.selectedEffectIds = [...currentIds, effectId];
        this.state.selectedEffectId = effectId;
      }
    } else {
      this.state.selectedEffectIds = [effectId];
      this.state.selectedEffectId = effectId;
    }
    this.state.hoverEffectId = null;
    this.state.brushControlActive = false;
    this.setCanvasCursor('');
    if (this.state.selectedEffectId) this.hideSelectionHint();
    else this.showSelectionHint();
    this.emit();
    this.renderOverlay();
  }

  clearSelectedEffect(): void {
    if (!this.state.selectedEffectId && this.state.selectedEffectIds.length === 0) return;
    this.finishColorEdit();
    this.clearSelectionState();
    this.emit();
    this.renderOverlay();
    if (this.state.mode === 'cursor') this.showSelectionHint();
  }

  setHoverEffect(effectId: string | null): void {
    if (this.state.hoverEffectId === effectId) return;
    this.state.hoverEffectId = effectId;
    this.renderOverlay();
  }

  private syncSelectedEffect(item: MaskImageItem | null): void {
    if (!item) {
      this.clearSelectionState();
      return;
    }
    const editableIds = new Set(
      item.effects.filter(isEditableEffect).map((effect) => effect.id)
    );
    const nextIds = this.state.selectedEffectIds.filter((id) => editableIds.has(id));
    this.state.selectedEffectIds = nextIds;
    if (
      !this.state.selectedEffectId ||
      !nextIds.includes(this.state.selectedEffectId)
    ) {
      this.state.selectedEffectId = nextIds[nextIds.length - 1] || null;
    }
  }

  private pushHistory(
    item: MaskImageItem,
    snapshot: MaskEffect[] = cloneEffects(item.effects)
  ): void {
    item.history.past.push(snapshot);
    if (item.history.past.length > 80) item.history.past.shift();
    item.history.future = [];
  }

  private afterEffectsChanged(item: MaskImageItem): void {
    this.syncSelectedEffect(item);
    if (!this.getSelectedEffect(item)) this.setCanvasCursor('');
    this.renderBase();
    this.renderOverlay();
    this.scheduleEffectSave(item);
    if (item.effects.length > 0) this.hideSelectionHint();
    this.emit();
    if (this.state.mode === 'cursor' && !this.getSelectedEffect(item)) {
      this.showSelectionHint();
    }
  }

  undo(): void {
    this.finishColorEdit();
    const item = this.getSelectedImage();
    if (!item || item.history.past.length === 0) return;
    item.history.future.push(cloneEffects(item.effects));
    item.effects = item.history.past.pop() || [];
    this.state.hoverEffectId = null;
    this.afterEffectsChanged(item);
  }

  redo(): void {
    this.finishColorEdit();
    const item = this.getSelectedImage();
    if (!item || item.history.future.length === 0) return;
    item.history.past.push(cloneEffects(item.effects));
    item.effects = item.history.future.pop() || [];
    this.state.hoverEffectId = null;
    this.afterEffectsChanged(item);
  }

  removeEffect(effectId: string): void {
    const item = this.getSelectedImage();
    if (!item) return;
    const effect = item.effects.find((entry) => entry.id === effectId);
    if (!effect) return;
    this.finishColorEdit();
    this.pushHistory(item);
    item.effects = item.effects.filter((entry) => entry.id !== effectId);
    if (this.state.hoverEffectId === effectId) this.state.hoverEffectId = null;
    this.afterEffectsChanged(item);
    this.toast(`已移除${TOOLS[effect.type].name}`);
  }

  removeSelectedEffects(): void {
    const item = this.getSelectedImage();
    if (!item) return;
    const selectedIds = new Set(
      this.getSelectedEffects(item).map((effect) => effect.id)
    );
    if (selectedIds.size === 0) return;
    this.finishColorEdit();
    this.pushHistory(item);
    item.effects = item.effects.filter((entry) => !selectedIds.has(entry.id));
    if (this.state.hoverEffectId && selectedIds.has(this.state.hoverEffectId)) {
      this.state.hoverEffectId = null;
    }
    this.clearSelectionState();
    this.afterEffectsChanged(item);
    this.toast(`已移除 ${selectedIds.size} 处打码`);
  }

  clearEffects(): void {
    const item = this.getSelectedImage();
    if (!item || item.effects.length === 0) return;
    this.finishColorEdit();
    this.pushHistory(item);
    item.effects = [];
    this.state.hoverEffectId = null;
    this.afterEffectsChanged(item);
    this.toast('已清空这张图的打码记录');
  }

  private addEffect(rect: { x: number; y: number; w: number; h: number }, color?: string): void {
    const item = this.getSelectedImage();
    if (!item) return;
    const chosenColor = isColorableType(this.state.tool)
      ? color || this.chooseEffectColor(this.state.tool as 'heart' | 'bar')
      : undefined;
    const effect: MaskEffect = {
      id: uid('effect'),
      type: this.state.tool,
      x: rect.x,
      y: rect.y,
      w: rect.w,
      h: rect.h,
      strength: this.state.strengths[this.state.tool],
      ...(chosenColor ? { color: chosenColor } : {}),
    };
    if (
      effect.type === 'heart' ||
      (effect.type === 'bar' && effect.mode !== 'line')
    ) {
      effect.transform = createRectTransform(effect);
    }
    this.pushHistory(item);
    item.effects.push(effect);
    if (this.state.mode === 'cursor' && isEditableEffect(effect)) {
      this.state.selectedEffectId = effect.id;
      this.state.selectedEffectIds = [effect.id];
    }
    this.afterEffectsChanged(item);
    this.toast(`已添加${TOOLS[effect.type].name}`);
  }

  // -- canvas rendering ----------------------------------------------------

  private syncCanvasSize(): void {
    const dom = this.dom;
    if (!dom?.canvasFrame || !dom.editorCanvas || !dom.overlayCanvas) return;
    const rect = dom.canvasFrame.getBoundingClientRect();
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const displayWidth = Math.max(1, rect.width);
    const displayHeight = Math.max(1, rect.height);
    const pixelWidth = Math.max(1, Math.round(displayWidth * dpr));
    const pixelHeight = Math.max(1, Math.round(displayHeight * dpr));
    if (
      dom.editorCanvas.width !== pixelWidth ||
      dom.editorCanvas.height !== pixelHeight
    ) {
      dom.editorCanvas.width = pixelWidth;
      dom.editorCanvas.height = pixelHeight;
      dom.overlayCanvas.width = pixelWidth;
      dom.overlayCanvas.height = pixelHeight;
    }
    this.state.surface = {
      width: displayWidth,
      height: displayHeight,
      dpr,
    };
  }

  private clearCanvas(
    ctx: CanvasRenderingContext2D,
    width: number,
    height: number,
    dpr: number
  ): void {
    ctx.save();
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, width, height);
    ctx.restore();
  }

  private resetViewport(): void {
    this.viewZoom = 1;
    this.viewPanX = 0;
    this.viewPanY = 0;
  }

  private clearSelectionState(): void {
    this.state.selectedEffectId = null;
    this.state.selectedEffectIds = [];
  }

  private renderBase(): void {
    if (!this.editorCtx) return;
    this.syncCanvasSize();
    const { width, height, dpr } = this.state.surface;
    const ctx = this.editorCtx;
    this.clearCanvas(ctx, width, height, dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    const item = this.getSelectedImage();
    if (!item || !item.loaded || !item.img) {
      this.state.view = { x: 0, y: 0, width: 0, height: 0, scale: 1 };
      return;
    }
    const padding = Math.max(18, Math.min(58, Math.min(width, height) * 0.066));
    const availableWidth = Math.max(1, width - padding * 2);
    const availableHeight = Math.max(1, height - padding * 2);
    const fitScale = Math.min(
      availableWidth / item.width,
      availableHeight / item.height
    );
    const fitWidth = item.width * fitScale;
    const fitHeight = item.height * fitScale;
    const zoom = clamp(this.viewZoom, MIN_VIEW_ZOOM, MAX_VIEW_ZOOM);
    this.viewZoom = zoom;
    const drawWidth = fitWidth * zoom;
    const drawHeight = fitHeight * zoom;
    const fitX = (width - fitWidth) / 2;
    const fitY = (height - fitHeight) / 2;
    const x = fitX + this.viewPanX;
    const y = fitY + this.viewPanY;
    this.state.view = {
      x,
      y,
      width: drawWidth,
      height: drawHeight,
      scale: fitScale * zoom,
    };

    ctx.save();
    ctx.shadowColor = 'rgba(0, 0, 0, 0.28)';
    ctx.shadowBlur = 26;
    ctx.shadowOffsetY = 11;
    ctx.drawImage(item.img, x, y, drawWidth, drawHeight);
    ctx.restore();

    item.effects.forEach((effect) => {
      renderEffect(ctx, item, effect, this.state.view, this.state.barColor);
    });

    ctx.save();
    ctx.strokeStyle = 'rgba(237, 241, 239, 0.2)';
    ctx.lineWidth = 1;
    ctx.strokeRect(x - 0.5, y - 0.5, drawWidth + 1, drawHeight + 1);
    ctx.restore();
  }

  private dragRect(): { x: number; y: number; w: number; h: number } | null {
    if (!this.drag || this.drag.mode !== 'rect') return null;
    const x = Math.min(this.drag.startX, this.drag.currentX);
    const y = Math.min(this.drag.startY, this.drag.currentY);
    const w = Math.abs(this.drag.currentX - this.drag.startX);
    const h = Math.abs(this.drag.currentY - this.drag.startY);
    return { x, y, w, h };
  }

  private setCanvasCursor(cursor: string): void {
    const next = cursor || '';
    const canvas = this.dom?.overlayCanvas;
    if (canvas && canvas.style.cursor !== next) canvas.style.cursor = next;
  }

  private updatePointerPosition(point: {
    cssX: number;
    cssY: number;
    inside: boolean;
  }): boolean {
    const pointer = this.state.pointer;
    if (point.inside) {
      const changed =
        !pointer.inside ||
        pointer.cssX !== point.cssX ||
        pointer.cssY !== point.cssY;
      pointer.cssX = point.cssX;
      pointer.cssY = point.cssY;
      pointer.inside = true;
      pointer.hasPosition = true;
      return changed;
    }
    const changed = pointer.inside;
    pointer.inside = false;
    return changed;
  }

  private clearBrushPointer(): boolean {
    const changed =
      this.state.pointer.inside || this.state.brushControlActive;
    this.state.pointer.inside = false;
    this.state.brushControlActive = false;
    return changed;
  }

  private resetBrushPointer(): void {
    this.state.pointer.inside = false;
    this.state.pointer.hasPosition = false;
    this.state.brushControlActive = false;
  }

  private drawBrushRange(
    ctx: CanvasRenderingContext2D,
    cssX: number,
    cssY: number
  ): void {
    const tool = this.state.tool;
    if (!TOOLS[tool].brush) return;
    const size = this.state.brushSizes[tool as 'mosaic' | 'blur' | 'eraser'];
    if (!Number.isFinite(size) || size <= 0) return;
    const radius = size / 2;
    const strokeOuter = 2.6;
    const strokeInner = 1.2;
    const outerRadius = Math.max(1, radius - strokeOuter / 2);
    const innerRadius = Math.max(
      0.75,
      outerRadius - strokeOuter / 2 + strokeInner / 2
    );
    ctx.save();
    ctx.beginPath();
    ctx.arc(cssX, cssY, outerRadius, 0, Math.PI * 2);
    ctx.strokeStyle = 'rgba(13, 17, 18, 0.82)';
    ctx.lineWidth = strokeOuter;
    ctx.stroke();
    ctx.beginPath();
    ctx.arc(cssX, cssY, innerRadius, 0, Math.PI * 2);
    ctx.strokeStyle = 'rgba(246, 249, 247, 0.96)';
    ctx.lineWidth = strokeInner;
    ctx.stroke();
    const dotRadius = clamp(radius * 0.12, 0.8, 2);
    ctx.beginPath();
    ctx.arc(cssX, cssY, dotRadius + 1.1, 0, Math.PI * 2);
    ctx.fillStyle = 'rgba(13, 17, 18, 0.76)';
    ctx.fill();
    ctx.beginPath();
    ctx.arc(cssX, cssY, dotRadius, 0, Math.PI * 2);
    ctx.fillStyle = 'rgba(246, 249, 247, 0.96)';
    ctx.fill();
    ctx.restore();
  }

  private drawOverlayLabel(
    ctx: CanvasRenderingContext2D,
    text: string,
    x: number,
    y: number,
    accentColor: string
  ): void {
    ctx.save();
    ctx.font = '600 10px "Avenir Next", "PingFang SC", sans-serif';
    const labelWidth = ctx.measureText(text).width + 15;
    const labelHeight = 22;
    const labelX = clamp(
      x,
      4,
      Math.max(4, this.state.surface.width - labelWidth - 4)
    );
    const labelY = y - labelHeight - 7 >= 4 ? y - labelHeight - 7 : y + 7;
    ctx.fillStyle = 'rgba(25, 29, 30, 0.92)';
    ctx.fillRect(labelX, labelY, labelWidth, labelHeight);
    ctx.fillStyle = accentColor;
    ctx.fillRect(labelX, labelY, 3, labelHeight);
    ctx.fillStyle = '#f1f4f2';
    ctx.textBaseline = 'middle';
    ctx.fillText(text, labelX + 8, labelY + labelHeight / 2 + 0.5);
    ctx.restore();
  }

  private drawTransformSelection(
    ctx: CanvasRenderingContext2D,
    effect: MaskEffect,
    view: MaskViewport
  ): void {
    const frame = getTransformFrame(effect, view, this.state.surface);
    if (!frame) return;
    const { geom } = frame;
    const traceOutline = () => {
      ctx.beginPath();
      ctx.moveTo(frame.corners[0].x, frame.corners[0].y);
      for (let index = 1; index < frame.corners.length; index += 1) {
        ctx.lineTo(frame.corners[index].x, frame.corners[index].y);
      }
      ctx.closePath();
      ctx.moveTo(frame.stemAnchor.x, frame.stemAnchor.y);
      ctx.lineTo(frame.rotate.x, frame.rotate.y);
      ctx.stroke();
    };
    ctx.save();
    ctx.lineJoin = 'miter';
    ctx.strokeStyle = 'rgba(12, 16, 17, 0.72)';
    ctx.lineWidth = 3.4;
    traceOutline();
    ctx.strokeStyle = OVERLAY_ACCENT;
    ctx.lineWidth = 1.25;
    traceOutline();
    ctx.fillStyle = '#f1f5f3';
    ctx.strokeStyle = '#1a2021';
    ctx.lineWidth = 1.2;
    for (const handle of frame.handles) {
      ctx.fillRect(handle.x - 4, handle.y - 4, 8, 8);
      ctx.strokeRect(handle.x - 4, handle.y - 4, 8, 8);
    }
    ctx.beginPath();
    ctx.arc(frame.rotate.x, frame.rotate.y, 5, 0, Math.PI * 2);
    ctx.fill();
    ctx.stroke();
    ctx.beginPath();
    ctx.arc(frame.rotate.x, frame.rotate.y, 1.6, 0, Math.PI * 2);
    ctx.fillStyle = OVERLAY_ACCENT;
    ctx.fill();

    if (
      this.drag?.mode === 'transform' &&
      this.drag.effectId === effect.id
    ) {
      let label = '';
      if (this.drag.transformType === 'resize') {
        label = `缩放 ${Math.round(geom.scaleX * 100)}% × ${Math.round(
          geom.scaleY * 100
        )}%`;
      } else if (this.drag.transformType === 'rotate') {
        const degrees = Math.round((geom.rotation * 180) / Math.PI);
        label = `旋转 ${((degrees % 360) + 360) % 360}°`;
      }
      if (label) {
        const minX = Math.min(...frame.corners.map((corner) => corner.x));
        const minY = Math.min(...frame.corners.map((corner) => corner.y));
        this.drawOverlayLabel(ctx, label, minX, minY, OVERLAY_ACCENT);
      }
    }
    ctx.restore();
  }

  private renderOverlay(): void {
    if (!this.overlayCtx) return;
    this.syncCanvasSize();
    const { width, height, dpr } = this.state.surface;
    const ctx = this.overlayCtx;
    this.clearCanvas(ctx, width, height, dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    const item = this.getSelectedImage();
    if (!item || !item.loaded) return;

    const selectedEffects = this.getSelectedEffects(item);
    const selectedIds = new Set(selectedEffects.map((effect) => effect.id));
    const hoverEffect = this.state.hoverEffectId
      ? item.effects.find((effect) => effect.id === this.state.hoverEffectId)
      : null;
    if (hoverEffect && !selectedIds.has(hoverEffect.id)) {
      if (isBrushEffect(hoverEffect)) {
        drawBrushHighlight(ctx, hoverEffect, this.state.view);
      } else if (hoverEffect.type === 'bar' && hoverEffect.mode === 'line') {
        drawBarLineHighlight(ctx, hoverEffect, this.state.view);
      } else {
        drawRectHighlight(ctx, hoverEffect, this.state.view);
      }
    }

    const view = this.state.view;

    if (this.drag?.mode === 'brush') {
      const preview: MaskEffect = {
        id: 'preview',
        type: this.drag.tool,
        mode: 'brush',
        points: this.drag.points,
        radius: this.drag.radius,
        strength: this.drag.strength,
      };
      renderBrushEffect(ctx, item, preview, view);
    }

    if (this.drag?.mode === 'line') {
      const preview: MaskEffect = {
        id: 'preview',
        type: 'bar',
        mode: 'line',
        start: { x: this.drag.startX, y: this.drag.startY },
        end: { x: this.drag.currentX, y: this.drag.currentY },
        width: this.drag.width,
        color: this.drag.color || this.state.barColor,
        strength: 100,
      };
      renderBarLine(ctx, preview, view, this.state.barColor);
      drawBarLineHighlight(ctx, preview, view);
      const startX = view.x + this.drag.startX * view.width;
      const startY = view.y + this.drag.startY * view.height;
      const endX = view.x + this.drag.currentX * view.width;
      const endY = view.y + this.drag.currentY * view.height;
      ctx.save();
      ctx.setLineDash([]);
      ctx.fillStyle = OVERLAY_ACCENT;
      ctx.strokeStyle = '#1c2021';
      ctx.lineWidth = 1.4;
      [startX, endX].forEach((x, index) => {
        const y = index === 0 ? startY : endY;
        ctx.beginPath();
        ctx.arc(x, y, 4, 0, Math.PI * 2);
        ctx.fill();
        ctx.stroke();
      });
      ctx.restore();
    }

    const rect = this.drag?.mode === 'rect' ? this.dragRect() : null;
    if (rect && this.drag?.mode === 'rect') {
      const x = view.x + rect.x * view.width;
      const y = view.y + rect.y * view.height;
      const w = rect.w * view.width;
      const h = rect.h * view.height;
      const tool = TOOLS[this.state.tool];
      const toolColor =
        this.drag.color ||
        (this.state.tool === 'heart' ? this.state.heartColor : tool.color);
      ctx.save();
      ctx.fillStyle = `${toolColor}22`;
      ctx.fillRect(x, y, w, h);
      ctx.strokeStyle = toolColor;
      ctx.lineWidth = 1.5;
      ctx.setLineDash([6, 4]);
      ctx.strokeRect(x + 0.75, y + 0.75, Math.max(0, w - 1.5), Math.max(0, h - 1.5));
      ctx.setLineDash([]);
      const tick = 8;
      ctx.strokeStyle = '#f4f6f3';
      ctx.lineWidth = 2;
      ctx.beginPath();
      ctx.moveTo(x, y + tick);
      ctx.lineTo(x, y);
      ctx.lineTo(x + tick, y);
      ctx.moveTo(x + w - tick, y);
      ctx.lineTo(x + w, y);
      ctx.lineTo(x + w, y + tick);
      ctx.moveTo(x, y + h - tick);
      ctx.lineTo(x, y + h);
      ctx.lineTo(x + tick, y + h);
      ctx.moveTo(x + w - tick, y + h);
      ctx.lineTo(x + w, y + h);
      ctx.lineTo(x + w, y + h - tick);
      ctx.stroke();
      const label = `${tool.name}  ${Math.round(rect.w * 100)}×${Math.round(
        rect.h * 100
      )}%`;
      this.drawOverlayLabel(ctx, label, x, y, toolColor);
      ctx.restore();
    }

    const activeTool = TOOLS[this.state.tool];
    const showBrushRange =
      this.state.mode === 'brush' &&
      activeTool.brush &&
      (!this.drag || this.drag.mode === 'brush') &&
      this.state.pointer.hasPosition &&
      (this.state.pointer.inside || this.state.brushControlActive);
    if (showBrushRange) {
      this.drawBrushRange(ctx, this.state.pointer.cssX, this.state.pointer.cssY);
    }

    if (this.drag?.mode === 'marquee' && this.drag.moved) {
      const marquee = this.marqueeRect(this.drag);
      ctx.save();
      ctx.fillStyle = 'rgba(168, 199, 250, 0.14)';
      ctx.strokeStyle = OVERLAY_ACCENT;
      ctx.lineWidth = 1.3;
      ctx.setLineDash([5, 4]);
      ctx.fillRect(marquee.x, marquee.y, marquee.w, marquee.h);
      ctx.strokeRect(
        marquee.x + 0.65,
        marquee.y + 0.65,
        Math.max(0, marquee.w - 1.3),
        Math.max(0, marquee.h - 1.3)
      );
      ctx.restore();
    }

    const marqueeDragging = this.drag?.mode === 'marquee';
    const selectedEffect = this.getSelectedEffect(item);
    for (const effect of selectedEffects) {
      if (effect.id === selectedEffect?.id && !marqueeDragging) continue;
      if (isBrushEffect(effect)) {
        drawBrushHighlight(ctx, effect, view);
      } else if (effect.type === 'bar' && effect.mode === 'line') {
        drawBarLineHighlight(ctx, effect, view);
      } else {
        drawRectHighlight(ctx, effect, view);
      }
    }
    if (selectedEffect && !marqueeDragging) {
      this.drawTransformSelection(ctx, selectedEffect, view);
    }
  }

  // -- pointer interaction -------------------------------------------------

  private pointToImage(event: PointerEvent): {
    x: number;
    y: number;
    cssX: number;
    cssY: number;
    inside: boolean;
  } {
    const canvas = this.dom?.overlayCanvas;
    if (!canvas) return { x: 0, y: 0, cssX: 0, cssY: 0, inside: false };
    const rect = canvas.getBoundingClientRect();
    const localX = event.clientX - rect.left;
    const localY = event.clientY - rect.top;
    const view = this.state.view;
    if (view.width <= 0 || view.height <= 0) {
      return { x: 0, y: 0, cssX: localX, cssY: localY, inside: false };
    }
    const x = (localX - view.x) / view.width;
    const y = (localY - view.y) / view.height;
    return {
      x: clamp(x, 0, 1),
      y: clamp(y, 0, 1),
      cssX: localX,
      cssY: localY,
      inside: x >= 0 && x <= 1 && y >= 0 && y <= 1,
    };
  }

  private marqueeRect(drag: MarqueeDrag): {
    x: number;
    y: number;
    w: number;
    h: number;
  } {
    return {
      x: Math.min(drag.startCssX, drag.currentCssX),
      y: Math.min(drag.startCssY, drag.currentCssY),
      w: Math.abs(drag.currentCssX - drag.startCssX),
      h: Math.abs(drag.currentCssY - drag.startCssY),
    };
  }

  private effectIntersectsMarquee(
    effect: MaskEffect,
    rect: { x: number; y: number; w: number; h: number }
  ): boolean {
    const frame = getTransformFrame(
      effect,
      this.state.view,
      this.state.surface
    );
    if (!frame) return false;
    const xs = frame.corners.map((corner) => corner.x);
    const ys = frame.corners.map((corner) => corner.y);
    const minX = Math.min(...xs);
    const maxX = Math.max(...xs);
    const minY = Math.min(...ys);
    const maxY = Math.max(...ys);
    return (
      maxX >= rect.x &&
      minX <= rect.x + rect.w &&
      maxY >= rect.y &&
      minY <= rect.y + rect.h
    );
  }

  private applyMarqueeSelection(
    item: MaskImageItem,
    drag: MarqueeDrag
  ): void {
    const rect = this.marqueeRect(drag);
    const hits = item.effects
      .filter(
        (effect) =>
          isEditableEffect(effect) && this.effectIntersectsMarquee(effect, rect)
      )
      .map((effect) => effect.id);
    const nextIds = drag.additive ? [...drag.baseIds] : [];
    for (const id of hits) {
      if (!nextIds.includes(id)) nextIds.push(id);
    }
    const nextPrimary = nextIds[nextIds.length - 1] || null;
    const changed =
      nextPrimary !== this.state.selectedEffectId ||
      nextIds.length !== this.state.selectedEffectIds.length ||
      nextIds.some((id, index) => id !== this.state.selectedEffectIds[index]);
    this.state.selectedEffectIds = nextIds;
    this.state.selectedEffectId = nextPrimary;
    if (changed) this.emit();
  }

  private startMarqueeDrag(
    event: PointerEvent,
    point: { cssX: number; cssY: number },
    additive: boolean
  ): void {
    const item = this.getSelectedImage();
    if (!item) return;
    event.preventDefault();
    try {
      this.dom?.overlayCanvas?.setPointerCapture(event.pointerId);
    } catch {
      // ignore
    }
    this.finishColorEdit();
    const originIds = this.getSelectedEffects(item).map((effect) => effect.id);
    const originPrimary = this.state.selectedEffectId;
    if (!additive) this.clearSelectionState();
    this.state.hoverEffectId = null;
    this.state.brushControlActive = false;
    this.drag = {
      mode: 'marquee',
      pointerId: event.pointerId,
      startCssX: point.cssX,
      startCssY: point.cssY,
      currentCssX: point.cssX,
      currentCssY: point.cssY,
      additive,
      moved: false,
      originIds,
      originPrimary,
      baseIds: additive ? originIds : [],
    };
    this.state.dragging = true;
    this.dom?.canvasFrame?.classList.add('is-dragging');
    this.hideSelectionHint();
    this.setCanvasCursor('crosshair');
    this.emit();
    this.renderOverlay();
  }

  private transformsDiffer(next: MaskTransform, origin: MaskTransform): boolean {
    const keys: Array<keyof MaskTransform> = [
      'centerX',
      'centerY',
      'scaleX',
      'scaleY',
      'rotation',
    ];
    return keys.some(
      (key) => Math.abs((next[key] ?? 0) - (origin[key] ?? 0)) > 0.00001
    );
  }

  private startTransformDrag(
    event: PointerEvent,
    effect: MaskEffect,
    hit: { kind: 'move' | 'rotate' | 'resize'; handle?: string; cursor: string },
    point: { cssX: number; cssY: number }
  ): void {
    const view = this.state.view;
    ensureEffectTransform(effect, view);
    const frame = getTransformFrame(effect, view, this.state.surface);
    if (!frame || !effect.transform) return;
    const handle = hit.handle || null;
    const hx = handle?.includes('e') ? 1 : handle?.includes('w') ? -1 : 0;
    const hy = handle?.includes('s') ? 1 : handle?.includes('n') ? -1 : 0;
    const actualHandle = frame.geom.toWorld(
      hx * frame.geom.halfWidth,
      hy * frame.geom.halfHeight
    );
    this.drag = {
      mode: 'transform',
      transformType: hit.kind === 'resize' ? 'resize' : hit.kind,
      handle,
      pointerId: event.pointerId,
      effectId: effect.id,
      originTransform: { ...effect.transform },
      startCssX: point.cssX,
      startCssY: point.cssY,
      resizeOriginHandle:
        hit.kind === 'resize'
          ? { x: view.x + actualHandle.x, y: view.y + actualHandle.y }
          : null,
      lastPointerAngle: Math.atan2(
        point.cssY - frame.center.y,
        point.cssX - frame.center.x
      ),
      rawRotation: effect.transform.rotation,
      startFrame: {
        center: { ...frame.center },
        halfWidth: frame.geom.halfWidth,
        halfHeight: frame.geom.halfHeight,
        ux: { ...frame.geom.ux },
        uy: { ...frame.geom.uy },
        rotation: frame.geom.rotation,
        scaleX: frame.geom.scaleX,
        scaleY: frame.geom.scaleY,
      },
      changed: false,
    };
    this.state.dragging = true;
    this.dom?.canvasFrame?.classList.add('is-dragging');
    this.hideSelectionHint();
    this.setCanvasCursor(hit.kind === 'rotate' ? 'grabbing' : hit.cursor || 'move');
    this.renderOverlay();
  }

  private updateTransformDrag(
    event: PointerEvent,
    point: { cssX: number; cssY: number }
  ): void {
    const item = this.getSelectedImage();
    const drag = this.drag;
    if (!item || drag?.mode !== 'transform') return;
    const effect = item.effects.find((entry) => entry.id === drag.effectId);
    if (!effect || !isEditableEffect(effect)) return;
    const view = this.state.view;
    const origin = drag.originTransform;
    let next: MaskTransform = { ...origin };

    if (drag.transformType === 'move') {
      const dxPx = point.cssX - drag.startCssX;
      const dyPx = point.cssY - drag.startCssY;
      if (!drag.changed && Math.hypot(dxPx, dyPx) < 0.5) return;
      next.centerX = origin.centerX + dxPx / Math.max(1, view.width);
      next.centerY = origin.centerY + dyPx / Math.max(1, view.height);
    } else if (drag.transformType === 'resize') {
      const frame = drag.startFrame;
      const handle = drag.handle || 'se';
      const hx = handle.includes('e') ? 1 : handle.includes('w') ? -1 : 0;
      const hy = handle.includes('s') ? 1 : handle.includes('n') ? -1 : 0;
      const pointerX = drag.resizeOriginHandle
        ? drag.resizeOriginHandle.x + (point.cssX - drag.startCssX)
        : point.cssX;
      const pointerY = drag.resizeOriginHandle
        ? drag.resizeOriginHandle.y + (point.cssY - drag.startCssY)
        : point.cssY;
      const minScale = 0.04;
      const maxScale = 40;
      const symmetric = event.ctrlKey || event.metaKey;
      let scaleX = frame.scaleX;
      let scaleY = frame.scaleY;
      let anchor: { x: number; y: number } | null = null;
      if (symmetric) {
        const vx = pointerX - frame.center.x;
        const vy = pointerY - frame.center.y;
        const projectedX = vx * frame.ux.x + vy * frame.ux.y;
        const projectedY = vx * frame.uy.x + vy * frame.uy.y;
        if (hx) {
          scaleX =
            projectedX / (hx * Math.max(0.001, frame.halfWidth));
        }
        if (hy) {
          scaleY =
            projectedY / (hy * Math.max(0.001, frame.halfHeight));
        }
      } else {
        anchor = {
          x:
            frame.center.x -
            frame.ux.x * (hx * frame.halfWidth * frame.scaleX) -
            frame.uy.x * (hy * frame.halfHeight * frame.scaleY),
          y:
            frame.center.y -
            frame.ux.y * (hx * frame.halfWidth * frame.scaleX) -
            frame.uy.y * (hy * frame.halfHeight * frame.scaleY),
        };
        const vx = pointerX - anchor.x;
        const vy = pointerY - anchor.y;
        const projectedX = vx * frame.ux.x + vy * frame.ux.y;
        const projectedY = vx * frame.uy.x + vy * frame.uy.y;
        if (hx) {
          scaleX =
            projectedX / (2 * hx * Math.max(0.001, frame.halfWidth));
        }
        if (hy) {
          scaleY =
            projectedY / (2 * hy * Math.max(0.001, frame.halfHeight));
        }
      }
      scaleX = clamp(scaleX, minScale, maxScale);
      scaleY = clamp(scaleY, minScale, maxScale);
      if (event.shiftKey && hx !== 0 && hy !== 0) {
        const ratioX = scaleX / frame.scaleX;
        const ratioY = scaleY / frame.scaleY;
        const factor =
          Math.abs(ratioX - 1) >= Math.abs(ratioY - 1) ? ratioX : ratioY;
        scaleX = clamp(frame.scaleX * factor, minScale, maxScale);
        scaleY = clamp(frame.scaleY * factor, minScale, maxScale);
      }
      let centerX: number;
      let centerY: number;
      if (symmetric || !anchor) {
        centerX = frame.center.x;
        centerY = frame.center.y;
      } else {
        const anchorLocalX = -hx * frame.halfWidth;
        const anchorLocalY = -hy * frame.halfHeight;
        centerX =
          anchor.x -
          frame.ux.x * (anchorLocalX * scaleX) -
          frame.uy.x * (anchorLocalY * scaleY);
        centerY =
          anchor.y -
          frame.ux.y * (anchorLocalX * scaleX) -
          frame.uy.y * (anchorLocalY * scaleY);
      }
      next = {
        centerX: (centerX - view.x) / Math.max(1, view.width),
        centerY: (centerY - view.y) / Math.max(1, view.height),
        scaleX,
        scaleY,
        rotation: frame.rotation,
      };
    } else if (drag.transformType === 'rotate') {
      const frame = drag.startFrame;
      const dx = point.cssX - frame.center.x;
      const dy = point.cssY - frame.center.y;
      if (Math.hypot(dx, dy) < 1) return;
      const angle = Math.atan2(dy, dx);
      let delta = angle - drag.lastPointerAngle;
      while (delta > Math.PI) delta -= Math.PI * 2;
      while (delta < -Math.PI) delta += Math.PI * 2;
      drag.lastPointerAngle = angle;
      drag.rawRotation += delta;
      let rotation = drag.rawRotation;
      if (event.shiftKey) {
        const step = Math.PI / 12;
        rotation = Math.round(rotation / step) * step;
      }
      next.rotation = rotation;
    }

    if (!this.transformsDiffer(next, origin)) {
      if (drag.changed) {
        effect.transform = { ...origin };
        drag.changed = false;
        this.renderBase();
        this.renderOverlay();
      }
      return;
    }

    effect.transform = next;
    drag.changed = true;
    this.renderBase();
    this.renderOverlay();
  }

  private refreshCanvasCursor(): void {
    const item = this.getSelectedImage();
    if (!item || !item.loaded) {
      this.setCanvasCursor('');
      return;
    }
    const pointer = this.state.pointer;
    this.updatePointerHover(item, {
      cssX: pointer.cssX,
      cssY: pointer.cssY,
      inside: pointer.inside,
    });
  }

  private updatePointerHover(
    item: MaskImageItem,
    point: { cssX: number; cssY: number; inside: boolean }
  ): void {
    if (this.drag?.mode === 'pan') {
      this.setCanvasCursor('grabbing');
      return;
    }
    if (this.spacePressed) {
      this.setCanvasCursor('grab');
      return;
    }
    if (this.state.mode !== 'cursor') {
      this.setCanvasCursor('');
      return;
    }
    let cursor = '';
    const selected = this.getSelectedEffect(item);
    if (selected) {
      const hit = hitTestTransform(
        selected,
        point.cssX,
        point.cssY,
        this.state.view,
        this.state.surface
      );
      if (hit) cursor = hit.cursor;
    }
    if (!cursor && point.inside) {
      const hoveredEffect = findEditableEffectAtPoint(
        item.effects,
        point.cssX,
        point.cssY,
        this.state.view
      );
      if (hoveredEffect) cursor = 'move';
    }
    this.setCanvasCursor(cursor);
  }

  private onPointerDown = (event: PointerEvent): void => {
    const isPanGesture =
      event.button === 1 || (event.button === 0 && this.spacePressed);
    if (!isPanGesture && event.button !== 0) return;
    const item = this.getSelectedImage();
    if (!item || !item.loaded) return;
    if (isPanGesture) {
      event.preventDefault();
      try {
        this.dom?.overlayCanvas?.setPointerCapture(event.pointerId);
      } catch {
        // ignore
      }
      this.drag = {
        mode: 'pan',
        pointerId: event.pointerId,
        startClientX: event.clientX,
        startClientY: event.clientY,
        originPanX: this.viewPanX,
        originPanY: this.viewPanY,
      };
      this.state.dragging = true;
      this.dom?.canvasFrame?.classList.add('is-dragging');
      this.setCanvasCursor('grabbing');
      this.emit();
      return;
    }
    const point = this.pointToImage(event);
    const pointerChanged = this.updatePointerPosition(point);

    if (this.state.mode === 'cursor') {
      const selected = this.getSelectedEffect(item);
      const modifierHeld =
        event.ctrlKey || event.metaKey || event.shiftKey;
      if (selected) {
        const hit = hitTestTransform(
          selected,
          point.cssX,
          point.cssY,
          this.state.view,
          this.state.surface
        );
        if (
          hit &&
          (!modifierHeld || hit.kind === 'resize' || hit.kind === 'rotate')
        ) {
          event.preventDefault();
          try {
            this.dom?.overlayCanvas?.setPointerCapture(event.pointerId);
          } catch {
            // ignore
          }
          this.startTransformDrag(event, selected, hit, point);
          return;
        }
      }
      if (modifierHeld) {
        if (!point.inside) return;
        const additiveHit = findEditableEffectAtPoint(
          item.effects,
          point.cssX,
          point.cssY,
          this.state.view
        );
        if (additiveHit) {
          event.preventDefault();
          this.setSelectedEffect(additiveHit.id, { additive: true });
          return;
        }
        this.startMarqueeDrag(event, point, true);
        return;
      }
      if (!point.inside) {
        if (this.state.selectedEffectId) this.clearSelectedEffect();
        this.setCanvasCursor('');
        return;
      }
      const hitEffect = findEditableEffectAtPoint(
        item.effects,
        point.cssX,
        point.cssY,
        this.state.view
      );
      if (hitEffect) {
        event.preventDefault();
        try {
          this.dom?.overlayCanvas?.setPointerCapture(event.pointerId);
        } catch {
          // ignore
        }
        if (this.state.selectedEffectId !== hitEffect.id) {
          this.setSelectedEffect(hitEffect.id);
        }
        this.startTransformDrag(
          event,
          hitEffect,
          { kind: 'move', cursor: 'move' },
          point
        );
        return;
      }
      if (point.inside) {
        this.startMarqueeDrag(event, point, false);
        return;
      }
      if (this.state.selectedEffectId) this.clearSelectedEffect();
      this.setCanvasCursor('');
      this.renderOverlay();
      return;
    }

    if (!point.inside) {
      if (pointerChanged && TOOLS[this.state.tool].brush) this.renderOverlay();
      return;
    }
    if (this.state.selectedEffectId) this.clearSelectionState();

    event.preventDefault();
    try {
      this.dom?.overlayCanvas?.setPointerCapture(event.pointerId);
    } catch {
      // ignore
    }

    const tool = TOOLS[this.state.tool];
    if (tool.brush) {
      this.drag = {
        mode: 'brush',
        pointerId: event.pointerId,
        tool: this.state.tool,
        points: [{ x: point.x, y: point.y }],
        radius:
          this.state.brushSizes[this.state.tool as 'mosaic' | 'blur' | 'eraser'] /
          2 /
          Math.max(1, this.state.view.width),
        strength: this.state.strengths[this.state.tool],
        currentX: point.x,
        currentY: point.y,
      };
    } else if (tool.line) {
      this.drag = {
        mode: 'line',
        pointerId: event.pointerId,
        startX: point.x,
        startY: point.y,
        currentX: point.x,
        currentY: point.y,
        width: this.state.barWidth / Math.max(1, this.state.view.width),
        color: this.chooseEffectColor('bar'),
      };
    } else {
      this.drag = {
        mode: 'rect',
        pointerId: event.pointerId,
        startX: point.x,
        startY: point.y,
        currentX: point.x,
        currentY: point.y,
        color: this.chooseEffectColor('heart'),
      };
    }
    this.state.dragging = true;
    this.dom?.canvasFrame?.classList.add('is-dragging');
    this.hideSelectionHint();
    this.emit();
    this.renderOverlay();
  };

  private onPointerMove = (event: PointerEvent): void => {
    const point = this.pointToImage(event);
    if (!this.drag) {
      const item = this.getSelectedImage();
      if (!item || !item.loaded) return;
      this.updatePointerHover(item, point);
      const pointerChanged = this.updatePointerPosition(point);
      if (
        pointerChanged &&
        this.state.mode === 'brush' &&
        TOOLS[this.state.tool].brush
      ) {
        this.renderOverlay();
      }
      return;
    }
    if (this.drag.pointerId !== event.pointerId) return;
    event.preventDefault();
    if (this.drag.mode === 'pan') {
      this.viewPanX =
        this.drag.originPanX + (event.clientX - this.drag.startClientX);
      this.viewPanY =
        this.drag.originPanY + (event.clientY - this.drag.startClientY);
      this.renderBase();
      this.renderOverlay();
      return;
    }
    if (this.drag.mode === 'marquee') {
      const drag = this.drag;
      drag.currentCssX = point.cssX;
      drag.currentCssY = point.cssY;
      if (
        !drag.moved &&
        Math.hypot(
          drag.currentCssX - drag.startCssX,
          drag.currentCssY - drag.startCssY
        ) >= MARQUEE_THRESHOLD_PX
      ) {
        drag.moved = true;
      }
      this.updatePointerPosition(point);
      if (drag.moved) {
        const item = this.getSelectedImage();
        if (item) this.applyMarqueeSelection(item, drag);
      }
      this.renderOverlay();
      return;
    }
    this.updatePointerPosition(point);

    if (this.drag.mode === 'transform') {
      this.updateTransformDrag(event, point);
      return;
    }

    if (this.drag.mode === 'brush') {
      if (point.inside) {
        const last = this.drag.points[this.drag.points.length - 1];
        const distance = Math.hypot(
          (point.x - last.x) * this.state.view.width,
          (point.y - last.y) * this.state.view.height
        );
        if (distance >= 1.4) {
          this.drag.points.push({ x: point.x, y: point.y });
        }
      }
      this.drag.currentX = point.x;
      this.drag.currentY = point.y;
      this.renderOverlay();
      return;
    }

    this.drag.currentX = point.x;
    this.drag.currentY = point.y;
    this.renderOverlay();
  };

  private onPointerUp = (event: PointerEvent): void => {
    if (!this.drag || this.drag.pointerId !== event.pointerId) return;
    const drag = this.drag;
    const endPoint = this.pointToImage(event);
    this.drag = null;
    this.state.dragging = false;
    this.updatePointerPosition(endPoint);
    this.dom?.canvasFrame?.classList.remove('is-dragging');
    this.emit();

    if (drag.mode === 'pan') {
      const item = this.getSelectedImage();
      if (item) this.updatePointerHover(item, endPoint);
      else this.setCanvasCursor('');
      this.renderOverlay();
      return;
    }

    if (drag.mode === 'marquee') {
      const item = this.getSelectedImage();
      drag.currentCssX = endPoint.cssX;
      drag.currentCssY = endPoint.cssY;
      if (item) {
        if (drag.moved) {
          this.applyMarqueeSelection(item, drag);
        } else if (!drag.additive) {
          this.clearSelectionState();
        }
        this.updatePointerHover(item, endPoint);
      }
      if (this.state.mode === 'cursor') {
        if (this.state.selectedEffectId) this.hideSelectionHint();
        else this.showSelectionHint();
      }
      this.refreshCanvasCursor();
      this.emit();
      this.renderOverlay();
      return;
    }

    if (drag.mode === 'transform') {
      const item = this.getSelectedImage();
      const effect = item?.effects.find((entry) => entry.id === drag.effectId);
      if (item && effect && drag.changed) {
        const snapshot = cloneEffects(item.effects);
        const previous = snapshot.find((entry) => entry.id === drag.effectId);
        if (previous) previous.transform = { ...drag.originTransform };
        this.pushHistory(item, snapshot);
        this.afterEffectsChanged(item);
      } else {
        this.renderBase();
        this.renderOverlay();
      }
      if (item) this.updatePointerHover(item, endPoint);
      return;
    }

    if (drag.mode === 'brush') {
      const item = this.getSelectedImage();
      if (item && drag.points.length > 0) {
        const effect: MaskEffect = {
          id: uid('effect'),
          type: drag.tool,
          mode: 'brush',
          points: drag.points.map((point) => ({ ...point })),
          radius: drag.radius,
          strength: drag.strength,
        };
        effect.transform = createBrushTransform(effect, this.state.view);
        this.pushHistory(item);
        item.effects.push(effect);
        this.afterEffectsChanged(item);
        this.updatePointerHover(item, endPoint);
      }
      this.renderOverlay();
      return;
    }

    if (drag.mode === 'line') {
      const item = this.getSelectedImage();
      const length = Math.hypot(
        (drag.currentX - drag.startX) * this.state.view.width,
        (drag.currentY - drag.startY) * this.state.view.height
      );
      if (item && length >= MIN_REGION_PIXELS) {
        const effect: MaskEffect = {
          id: uid('effect'),
          type: 'bar',
          mode: 'line',
          start: { x: drag.startX, y: drag.startY },
          end: { x: drag.currentX, y: drag.currentY },
          width: drag.width,
          color: drag.color || this.state.barColor,
          strength: this.state.strengths.bar,
        };
        effect.transform = createBarTransform(effect, this.state.view);
        this.pushHistory(item);
        item.effects.push(effect);
        this.afterEffectsChanged(item);
        this.updatePointerHover(item, endPoint);
      } else {
        this.toast('直线太短了，再拖长一点');
      }
      this.renderOverlay();
      return;
    }

    const rect = {
      x: Math.min(drag.startX, drag.currentX),
      y: Math.min(drag.startY, drag.currentY),
      w: Math.abs(drag.currentX - drag.startX),
      h: Math.abs(drag.currentY - drag.startY),
    };
    const pixelWidth = rect.w * this.state.view.width;
    const pixelHeight = rect.h * this.state.view.height;
    if (pixelWidth >= MIN_REGION_PIXELS && pixelHeight >= MIN_REGION_PIXELS) {
      this.addEffect(rect, drag.color);
    } else {
      this.toast('框太小了，再拖大一点');
    }
    const item = this.getSelectedImage();
    if (item) this.updatePointerHover(item, endPoint);
    this.renderOverlay();
  };

  private onPointerCancel = (): void => {
    const hadPreview = this.clearBrushPointer();
    if (this.drag) {
      this.cancelDrag();
    } else if (
      hadPreview &&
      this.state.mode === 'brush' &&
      TOOLS[this.state.tool].brush
    ) {
      this.renderOverlay();
    }
  };

  private onPointerLeave = (): void => {
    if (!this.drag) this.setCanvasCursor('');
    const hadPreview = this.clearBrushPointer();
    if (
      hadPreview &&
      this.state.mode === 'brush' &&
      TOOLS[this.state.tool].brush
    ) {
      this.renderOverlay();
    }
  };

  /**
   * Photoshop-style Alt + wheel resizes the active brush or bar width.
   * Ctrl/Cmd + wheel zooms the canvas around the cursor.
   */
  private onWheel = (event: WheelEvent): void => {
    if (!event.deltaY) return;
    if (event.ctrlKey || event.metaKey) {
      event.preventDefault();
      event.stopPropagation();
      this.zoomCanvasAt(
        event.clientX,
        event.clientY,
        event.deltaY,
        event.deltaMode
      );
      return;
    }
    if (!event.altKey) return;
    if (this.state.mode !== 'brush') return;
    const tool = TOOLS[this.state.tool];
    if (!tool.brush && !tool.line) return;
    event.preventDefault();
    event.stopPropagation();
    this.adjustBrushSizeByWheel(event.deltaY);
  };

  zoomCanvasAt(
    clientX: number,
    clientY: number,
    deltaY: number,
    deltaMode = 0
  ): boolean {
    const item = this.getSelectedImage();
    const canvas = this.dom?.overlayCanvas;
    if (!item?.loaded || !canvas || !deltaY || this.drag) return false;
    const rect = canvas.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return false;
    const normalizedDelta =
      deltaMode === 1
        ? deltaY * 16
        : deltaMode === 2
          ? deltaY * Math.max(1, this.state.surface.height)
          : deltaY;
    const nextZoom = clamp(
      this.viewZoom * Math.exp(-normalizedDelta * WHEEL_ZOOM_SPEED),
      MIN_VIEW_ZOOM,
      MAX_VIEW_ZOOM
    );
    if (Math.abs(nextZoom - this.viewZoom) < 0.0001) return false;
    const old = this.state.view;
    if (old.width <= 0 || old.height <= 0) return false;
    const ratio = nextZoom / this.viewZoom;
    const px = clientX - rect.left;
    const py = clientY - rect.top;
    const fitX = old.x - this.viewPanX;
    const fitY = old.y - this.viewPanY;
    const nextX = px - (px - old.x) * ratio;
    const nextY = py - (py - old.y) * ratio;
    this.viewZoom = nextZoom;
    this.viewPanX = nextX - fitX;
    this.viewPanY = nextY - fitY;
    this.renderBase();
    this.renderOverlay();
    this.emit();
    return true;
  }

  adjustBrushSizeByWheel(deltaY: number): boolean {
    if (this.state.mode !== 'brush' || !deltaY) return false;
    const tool = TOOLS[this.state.tool];
    if (!tool.brush && !tool.line) return false;
    const min = tool.line ? BAR_WIDTH_MIN : BRUSH_SIZE_MIN;
    const max = tool.line ? BAR_WIDTH_MAX : BRUSH_SIZE_MAX;
    const current = tool.line
      ? this.state.barWidth
      : this.state.brushSizes[this.state.tool as 'mosaic' | 'blur' | 'eraser'];
    const direction = deltaY < 0 ? 1 : -1;
    const step = Math.max(1, Math.round(current * 0.1));
    const next = clamp(current + direction * step, min, max);
    if (next === current) return false;
    this.setBrushSize(next);
    return true;
  }

  cancelDrag(): void {
    if (!this.drag) return;
    const drag = this.drag;
    if (drag.mode === 'marquee') {
      const item = this.getSelectedImage();
      const editable = new Set(
        item
          ? item.effects.filter(isEditableEffect).map((effect) => effect.id)
          : []
      );
      const restored = drag.originIds.filter((id) => editable.has(id));
      this.drag = null;
      this.state.dragging = false;
      this.dom?.canvasFrame?.classList.remove('is-dragging');
      this.state.selectedEffectIds = restored;
      this.state.selectedEffectId =
        drag.originPrimary && restored.includes(drag.originPrimary)
          ? drag.originPrimary
          : restored[restored.length - 1] || null;
      this.refreshCanvasCursor();
      if (this.state.mode === 'cursor') {
        if (this.state.selectedEffectId) this.hideSelectionHint();
        else this.showSelectionHint();
      }
      this.emit();
      this.renderOverlay();
      return;
    }
    if (drag.mode === 'transform') {
      const item = this.getSelectedImage();
      const effect = item?.effects.find((entry) => entry.id === drag.effectId);
      if (effect && drag.originTransform) {
        effect.transform = { ...drag.originTransform };
      }
      this.drag = null;
      this.state.dragging = false;
      this.dom?.canvasFrame?.classList.remove('is-dragging');
      this.setCanvasCursor('');
      this.emit();
      this.renderBase();
      this.renderOverlay();
      return;
    }
    this.drag = null;
    this.state.dragging = false;
    this.dom?.canvasFrame?.classList.remove('is-dragging');
    this.refreshCanvasCursor();
    this.emit();
    this.renderOverlay();
  }

  // -- global events -------------------------------------------------------

  private onFileInputChange = (): void => {
    const input = this.dom?.fileInput;
    if (!input) return;
    const files = Array.from(input.files || []);
    input.value = '';
    this.addFiles(files);
  };

  private onFolderInputChange = (): void => {
    const input = this.dom?.folderInput;
    if (!input) return;
    const files = Array.from(input.files || []);
    input.value = '';
    this.addFiles(files);
  };

  triggerFilePicker(): void {
    this.dom?.fileInput?.click();
  }

  triggerFolderPicker(): void {
    this.dom?.folderInput?.click();
  }

  openDemoImages(): void {
    this.addFiles(demoFiles(), {
      message: '已载入 4 张示例图，直接拖框试试',
    });
  }

  async pasteFromClipboard(): Promise<void> {
    if (!navigator.clipboard?.read) {
      this.toast('请直接按 ⌘V（Windows 用 Ctrl+V）粘贴图片');
      return;
    }
    try {
      const items = await navigator.clipboard.read();
      const files: File[] = [];
      for (const item of items) {
        const imageType = item.types.find((type) => type.startsWith('image/'));
        if (!imageType) continue;
        const blob = await item.getType(imageType);
        const extension =
          imageType.split('/')[1]?.replace('jpeg', 'jpg') || 'png';
        files.push(
          new File([blob], `剪贴板-${files.length + 1}.${extension}`, {
            type: imageType,
            lastModified: Date.now() + files.length,
          })
        );
      }
      if (files.length === 0) {
        this.toast('剪贴板里没有图片');
        return;
      }
      this.addFiles(files, { message: `已从剪贴板加入 ${files.length} 张图片` });
    } catch {
      this.toast('浏览器没有剪贴板权限，直接按 ⌘V 即可粘贴');
    }
  }

  private onWindowPaste = (event: ClipboardEvent): void => {
    if (this.state.importModal.open || this.state.exportModal.open) return;
    const files = readClipboardFiles(event.clipboardData);
    if (files.length === 0) return;
    event.preventDefault();
    this.addFiles(files, { message: `已粘贴 ${files.length} 张图片` });
  };

  private onDragEnter = (event: DragEvent): void => {
    if (!hasFilePayload(event)) return;
    event.preventDefault();
    this.dragDepth += 1;
    if (!this.state.dragOverlay) {
      this.state.dragOverlay = true;
      this.emit();
    }
  };

  private onDragOver = (event: DragEvent): void => {
    if (!hasFilePayload(event)) return;
    event.preventDefault();
    if (event.dataTransfer) event.dataTransfer.dropEffect = 'copy';
  };

  private onDragLeave = (event: DragEvent): void => {
    if (!hasFilePayload(event)) return;
    this.dragDepth = Math.max(0, this.dragDepth - 1);
    if (this.dragDepth === 0 && this.state.dragOverlay) {
      this.state.dragOverlay = false;
      this.emit();
    }
  };

  private onDrop = async (event: DragEvent): Promise<void> => {
    if (!hasFilePayload(event)) return;
    event.preventDefault();
    this.dragDepth = 0;
    if (this.state.dragOverlay) {
      this.state.dragOverlay = false;
      this.emit();
    }
    const files = await filesFromDrop(event.dataTransfer);
    this.addFiles(files);
  };

  private onWindowPointerUp = (): void => {
    if (this.state.brushControlActive) {
      this.state.brushControlActive = false;
      this.renderOverlay();
    }
  };

  private onWindowBlur = (): void => {
    this.spacePressed = false;
    const hadPreview = this.clearBrushPointer();
    if (this.drag) this.cancelDrag();
    else if (
      hadPreview &&
      this.state.mode === 'brush' &&
      TOOLS[this.state.tool].brush
    ) {
      this.renderOverlay();
    } else {
      this.refreshCanvasCursor();
    }
  };

  private onVisibilityChange = (): void => {
    if (document.visibilityState === 'hidden') {
      void this.persistence?.flush();
    }
  };

  private onPageHide = (): void => {
    void this.persistence?.flush();
  };

  private onWindowKeyDown = (event: KeyboardEvent): void => {
    const target = event.target;
    const isEditable =
      target instanceof HTMLElement &&
      (/input|textarea|select/i.test(target.tagName) || target.isContentEditable);
    const modalOpen =
      this.state.importModal.open || this.state.exportModal.open;
    const meta = event.metaKey || event.ctrlKey;
    const key = event.key.toLowerCase();

    if (event.key === 'Escape') {
      // Let an open popover (FilterSelect / CascadeMenu) handle Escape first so
      // the surrounding modal stays open; its own capture listener closes it.
      if (
        typeof document !== 'undefined' &&
        document.querySelector('.filter-select-panel, .cascade-menu-panel')
      ) {
        return;
      }
      if (this.state.importModal.open) {
        event.preventDefault();
        event.stopImmediatePropagation();
        this.closeImportModal();
        return;
      }
      if (this.state.exportModal.open) {
        event.preventDefault();
        event.stopImmediatePropagation();
        this.closeExportModal();
        return;
      }
      if (this.drag) {
        event.preventDefault();
        event.stopImmediatePropagation();
        this.cancelDrag();
        return;
      }
      if (this.state.selectedEffectId) {
        event.preventDefault();
        event.stopImmediatePropagation();
        this.clearSelectedEffect();
        return;
      }
      return;
    }

    if (modalOpen) return;

    if (
      (key === 'delete' || key === 'backspace') &&
      !isEditable &&
      this.state.selectedEffectIds.length > 0
    ) {
      event.preventDefault();
      event.stopImmediatePropagation();
      this.removeSelectedEffects();
      return;
    }

    if (event.code === 'Space' || event.key === ' ') {
      if (isEditable || event.metaKey || event.ctrlKey || event.altKey) return;
      event.preventDefault();
      event.stopImmediatePropagation();
      if (event.repeat || this.spacePressed) return;
      this.spacePressed = true;
      this.refreshCanvasCursor();
      return;
    }

    if (meta && key === 'z' && !isEditable) {
      event.preventDefault();
      event.stopImmediatePropagation();
      if (event.shiftKey) this.redo();
      else this.undo();
      return;
    }
    if (meta && key === 'y' && !isEditable) {
      event.preventDefault();
      event.stopImmediatePropagation();
      this.redo();
      return;
    }
    if (meta && key === 'o' && !isEditable) {
      event.preventDefault();
      event.stopImmediatePropagation();
      this.triggerFilePicker();
      return;
    }
    if (meta && key === 'c' && !isEditable) {
      event.preventDefault();
      event.stopImmediatePropagation();
      void this.copyCurrentImageToClipboard();
      return;
    }
    if (isEditable || meta || event.altKey) return;
    if (MODE_KEYS[key]) {
      event.preventDefault();
      event.stopImmediatePropagation();
      this.setMode(MODE_KEYS[key]);
      return;
    }
    if (TOOL_KEYS[key]) {
      event.preventDefault();
      event.stopImmediatePropagation();
      this.setTool(TOOL_KEYS[key]);
    }
  };

  private onMouseDown = (event: MouseEvent): void => {
    if (event.button === 1) event.preventDefault();
  };

  private onContextMenu = (event: MouseEvent): void => {
    if (this.state.mode === 'cursor' || this.drag?.mode === 'transform') {
      event.preventDefault();
    }
  };

  private onWindowKeyUp = (event: KeyboardEvent): void => {
    if (event.code !== 'Space' && event.key !== ' ') return;
    if (!this.spacePressed) return;
    event.preventDefault();
    this.spacePressed = false;
    if (!this.drag || this.drag.mode === 'pan') {
      this.refreshCanvasCursor();
    }
  };

  // -- local export --------------------------------------------------------

  async copyCurrentImageToClipboard(): Promise<void> {
    if (this.state.copying || this.state.exporting) return;
    const item = this.getSelectedImage();
    if (!item || !item.loaded) return;
    const canWriteImage =
      typeof navigator !== 'undefined' &&
      typeof navigator.clipboard?.write === 'function' &&
      typeof ClipboardItem !== 'undefined';
    if (!canWriteImage) {
      this.toast('当前浏览器不支持复制图片到剪贴板，请改用导出', true);
      return;
    }
    this.state.copying = true;
    this.emit();
    try {
      const canvas = renderItemCanvas(item, 'image/png');
      if (!canvas) throw new Error('图片还没有准备好');
      const blob = await canvasToBlob(canvas, 'image/png');
      await navigator.clipboard.write([new ClipboardItem({ 'image/png': blob })]);
      this.toast('已复制编辑后的图片到剪贴板（PNG）');
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error);
      this.toast(`复制到剪贴板失败：${message || '未知错误'}`, true);
    } finally {
      this.state.copying = false;
      this.emit();
    }
  }

  async exportCurrentImage(): Promise<void> {
    if (this.state.exporting || this.state.copying) return;
    const item = this.getSelectedImage();
    if (!item || !item.loaded) return;
    this.state.exporting = true;
    this.emit();
    try {
      const canvas = renderItemCanvas(item, this.state.format);
      if (!canvas) throw new Error('图片还没有准备好');
      const blob = await canvasToBlob(canvas, this.state.format);
      const filename = outputName(item, this.state.format);
      downloadBlob(blob, filename);
      this.toast(`已导出「${filename}」`);
    } catch (error) {
      this.toast(error instanceof Error ? error.message : '导出失败', true);
    } finally {
      this.state.exporting = false;
      this.emit();
    }
  }

  async exportAllImages(): Promise<void> {
    if (this.state.exporting) return;
    const items = this.state.images.filter((item) => item.loaded);
    if (items.length === 0) return;
    this.state.exporting = true;
    this.state.packingProgress = { current: 0, total: items.length };
    this.emit();
    const names = uniqueOutputNames(items, this.state.format);
    const entries: Array<{ name: string; data: Uint8Array }> = [];
    try {
      for (let index = 0; index < items.length; index += 1) {
        const item = items[index];
        this.state.packingProgress = { current: index + 1, total: items.length };
        this.emit();
        await new Promise((resolve) => window.setTimeout(resolve, 20));
        const canvas = renderItemCanvas(item, this.state.format);
        if (!canvas) continue;
        const blob = await canvasToBlob(canvas, this.state.format);
        const data = new Uint8Array(await blob.arrayBuffer());
        entries.push({ name: names[index], data });
      }
      if (entries.length === 0) throw new Error('没有可导出的图片');
      const zip = makeZip(entries);
      const date = new Date().toISOString().slice(0, 10);
      downloadBlob(zip, `masked-${date}.zip`);
      this.toast(`已打包 ${entries.length} 张图片`);
    } catch (error) {
      this.toast(error instanceof Error ? error.message : '打包失败', true);
    } finally {
      this.state.exporting = false;
      this.state.packingProgress = null;
      this.emit();
    }
  }

  // -- workspace bridge: collections & import ------------------------------

  getCollectionPath(collectionId: string | null | undefined): string {
    return collectionPathLabel(collectionId, this.host.collections);
  }

  getImportCollections(): Array<{
    id: string;
    label: string;
    count: number;
    collection: CollectionItem;
  }> {
    const collections = this.host.collections.filter(isImportSourceCollection);
    return collections
      .map((collection) => {
        const assets = this.host
          .getResolvedCollectionAssets(collection.id)
          .filter(
            (asset) =>
              !asset.trashed && asset.kind === 'image' && !asset.linked
          );
        return {
          id: collection.id,
          label: collectionPathLabel(collection.id, this.host.collections),
          count: assets.length,
          collection,
        };
      })
      .sort((a, b) => naturalCompare(a.label, b.label));
  }

  getExportTargetCollections(): Array<{
    id: string;
    label: string;
    collection: CollectionItem;
  }> {
    return this.host.collections
      .filter(isUploadTargetCollection)
      .map((collection) => ({
        id: collection.id,
        label: collectionPathLabel(collection.id, this.host.collections),
        collection,
      }))
      .sort((a, b) => naturalCompare(a.label, b.label));
  }

  getExportParentCollections(): Array<{
    id: string;
    label: string;
    collection: CollectionItem;
  }> {
    return this.getExportTargetCollections();
  }

  private findAssetSource(asset: MediaAsset): MaskSourceInfo {
    const collection = asset.collectionId
      ? this.host.collections.find((col) => col.id === asset.collectionId) || null
      : null;
    return {
      workspaceId: this.host.workspaceId,
      assetId: asset.id,
      collectionId: collection?.id || asset.collectionId || null,
      collectionName: collection?.name || undefined,
      collectionPath: collection
        ? collectionPathLabel(collection.id, this.host.collections)
        : asset.collectionId
          ? collectionPathLabel(asset.collectionId, this.host.collections)
          : undefined,
      originalFilename: asset.title || undefined,
      dimensions: asset.dimensions || null,
      variant: 'orig',
    };
  }

  private async assetToMaskFile(
    asset: MediaAsset,
    collection: CollectionItem | null,
    variant: 'current' | 'orig' = 'orig'
  ): Promise<MaskInputFile> {
    const attempts: Array<'mask-base' | 'orig' | 'current'> = [];
    const pushAttempt = (candidate: 'mask-base' | 'orig' | 'current') => {
      if (!attempts.includes(candidate)) attempts.push(candidate);
    };
    // Masked exports keep the clean base in mask-base and editable regions in
    // maskData; prefer those over the baked orig pixels when re-importing.
    if (asset.maskBaseUrl) pushAttempt('mask-base');
    pushAttempt(variant);
    pushAttempt('current');
    let fetched: { blob: Blob; contentType: string } | null = null;
    let usedVariant: 'mask-base' | 'orig' | 'current' = attempts[0] ?? variant;
    let lastError: unknown = null;
    for (const attempt of attempts) {
      try {
        const result = await apiClient.fetchAssetBlob(asset.id, attempt);
        if (!result.blob || result.blob.size === 0) {
          lastError = new Error('原图内容为空');
          continue;
        }
        fetched = result;
        usedVariant = attempt;
        break;
      } catch (error) {
        lastError = error;
      }
    }
    if (!fetched) {
      throw lastError instanceof Error ? lastError : new Error('原图内容为空');
    }
    const title = asset.title || `${asset.id}.png`;
    const filename = ensureImageFilename(title, fetched.contentType);
    const type =
      fetched.blob.type && fetched.blob.type !== 'application/octet-stream'
        ? fetched.blob.type
        : imageMimeForFilename(filename);
    const file = new File([fetched.blob], filename, {
      type,
      lastModified: Number(asset.createdAt) || Date.now(),
    }) as MaskInputFile;
    const source = this.findAssetSource(asset);
    if (collection) {
      source.collectionId = collection.id;
      source.collectionName = collection.name;
      source.collectionPath = collectionPathLabel(
        collection.id,
        this.host.collections
      );
    }
    source.variant = usedVariant;
    try {
      file.maskSource = source;
      file.maskRelativePath = `${source.collectionPath || '根'}/${filename}`;
      file.maskEffects = restoredEffects(asset.maskData);
    } catch {
      // Non-extensible File still works; source metadata is optional.
    }
    return file;
  }

  async importWorkspaceCollection(
    collectionId: string,
    options: {
      silent?: boolean;
      onProgress?: (text: string) => void;
    } = {}
  ): Promise<number> {
    const collection =
      this.host.collections.find((col) => col.id === collectionId) || null;
    if (!collection || collection.trashed) {
      this.toast('集合不存在或已移入回收站', true);
      return 0;
    }
    if (collection.datasetType === 'annotation') {
      this.toast('标注数据集不能作为打码导入来源', true);
      return 0;
    }
    const images = this.host
      .getResolvedCollectionAssets(collection.id)
      .filter(
        (asset) => !asset.trashed && asset.kind === 'image' && !asset.linked
      );
    if (images.length === 0) {
      this.toast('该集合里没有可导入的图片', true);
      return 0;
    }
    const sorted = [...images].sort((a, b) =>
      naturalCompare(a.title || a.id, b.title || b.id)
    );
    const files: MaskInputFile[] = [];
    const failures: Array<{ title: string; message: string }> = [];
    for (let index = 0; index < sorted.length; index += 1) {
      const asset = sorted[index];
      const title = asset.title || `${asset.id}.png`;
      const progressText = `正在读取原图 ${index + 1}/${sorted.length}：${title}`;
      options.onProgress?.(progressText);
      if (this.state.importModal.open) {
        this.setModalStatus('import', progressText);
      }
      try {
        const file = await this.assetToMaskFile(asset, collection, 'orig');
        files.push(file);
      } catch (error) {
        failures.push({
          title,
          message: error instanceof Error ? error.message : String(error),
        });
      }
    }
    let added: MaskImageItem[] = [];
    if (files.length > 0) {
      added = this.addFiles(files, {
        message: options.silent
          ? `已从工作区读取 ${files.length} 张图片`
          : `已从工作区读取 ${files.length} 张图片`,
      });
      if (added.length > 0) {
        this.state.exportModal.exportRun = null;
        this.state.exportModal.resultKind = null;
        this.state.exportModal.singleFailure = null;
        this.state.exportModal.lastSingleKey = null;
        this.emit();
      }
    }
    const restoredRegions = added.reduce(
      (sum, item) => sum + item.effects.length,
      0
    );
    if (failures.length === 0) {
      const message =
        restoredRegions > 0
          ? `已导入 ${files.length} 张原图到遮一下，恢复 ${restoredRegions} 处打码记录。来源集合与原资产未被修改。`
          : `已导入 ${files.length} 张原图到遮一下。来源集合与原资产未被修改。`;
      if (this.state.importModal.open) {
        this.setModalStatus('import', message, 'success');
      } else if (options.silent && files.length > 0) {
        // handleSeed shows a compact summary toast.
      } else {
        this.toast(message);
      }
    } else {
      const first = failures[0];
      const message = `已读取 ${files.length} 张，${failures.length} 张失败：${first.title}（${first.message}）`;
      if (this.state.importModal.open) {
        this.setModalStatus('import', message, 'error');
      }
      this.toast(`${failures.length} 张工作区图片读取失败`, true);
    }
    return added.length;
  }

  async importWorkspaceAssets(
    assetIds: string[],
    options: { silent?: boolean } = {}
  ): Promise<number> {
    const wanted = Array.from(new Set(assetIds.filter(Boolean)));
    const assets = wanted
      .map((id) => this.host.assets.find((asset) => asset.id === id) || null)
      .filter(
        (asset): asset is MediaAsset =>
          Boolean(asset && !asset.trashed && asset.kind === 'image' && !asset.linked)
      );
    if (assets.length === 0) {
      this.toast('没有找到可读取的工作区图片', true);
      return 0;
    }
    const sorted = [...assets].sort((a, b) =>
      naturalCompare(a.title || a.id, b.title || b.id)
    );
    const files: MaskInputFile[] = [];
    const failures: Array<{ title: string; message: string }> = [];
    for (let index = 0; index < sorted.length; index += 1) {
      const asset = sorted[index];
      const title = asset.title || `${asset.id}.png`;
      const progressText = `正在读取原图 ${index + 1}/${sorted.length}：${title}`;
      if (this.state.importModal.open) this.setModalStatus('import', progressText);
      try {
        const collection = asset.collectionId
          ? this.host.collections.find((c) => c.id === asset.collectionId) || null
          : null;
        files.push(await this.assetToMaskFile(asset, collection, 'orig'));
      } catch (error) {
        failures.push({
          title,
          message: error instanceof Error ? error.message : String(error),
        });
      }
    }
    let added: MaskImageItem[] = [];
    if (files.length > 0) {
      added = this.addFiles(files, {
        message: `已从工作区读取 ${files.length} 张图片`,
      });
      if (added.length > 0) {
        this.state.exportModal.exportRun = null;
        this.state.exportModal.resultKind = null;
        this.state.exportModal.singleFailure = null;
        this.state.exportModal.lastSingleKey = null;
        this.emit();
      }
    }
    const restoredRegions = added.reduce(
      (sum, item) => sum + item.effects.length,
      0
    );
    if (failures.length > 0) {
      this.toast(`${failures.length} 张工作区图片读取失败`, true);
    } else if (!options.silent && files.length > 0) {
      this.toast(
        restoredRegions > 0
          ? `已从工作区读取 ${files.length} 张图片，恢复 ${restoredRegions} 处打码记录`
          : `已从工作区读取 ${files.length} 张图片`
      );
    }
    return added.length;
  }

  openImportModal(): void {
    this.state.importModal.open = true;
    this.state.importModal.importing = false;
    const collections = this.getImportCollections();
    const current = collections.find(
      (entry) => entry.id === this.state.importModal.collectionId
    );
    let nextId = current?.id || '';
    if (!nextId) {
      nextId =
        collections.find((entry) => entry.count > 0)?.id ||
        collections[0]?.id ||
        '';
    }
    this.state.importModal.collectionId = nextId;
    if (collections.length === 0) {
      this.setModalStatus(
        'import',
        '当前工作区还没有可用集合。请先在素材库创建集合或添加图片。',
        'error'
      );
    } else {
      this.setModalStatus(
        'import',
        `已读取 ${collections.length} 个可用集合（已过滤回收站与标注数据集）。`
      );
    }
  }

  closeImportModal(): void {
    if (this.state.importModal.importing) return;
    this.state.importModal.open = false;
    this.emit();
  }

  setImportCollectionId(collectionId: string): void {
    this.state.importModal.collectionId = collectionId;
    const entry = this.getImportCollections().find((item) =>
      collectionId ? item.id === collectionId : true
    );
    if (entry) {
      this.setModalStatus(
        'import',
        entry.count > 0
          ? `已选择「${entry.label}」，包含 ${entry.count} 张图片。导入过程只读。`
          : `「${entry.label}」当前没有可导入的图片。`,
        entry.count > 0 ? 'normal' : 'error'
      );
    } else {
      this.setModalStatus('import', '只能读取当前工作区，不会修改来源集合或原资产。');
    }
  }

  async confirmImportCollection(): Promise<void> {
    if (this.state.importModal.importing) return;
    const collectionId = this.state.importModal.collectionId;
    if (!collectionId) {
      this.setModalStatus('import', '请选择包含图片的未回收集合。', 'error');
      return;
    }
    const entry = this.getImportCollections().find((item) => item.id === collectionId);
    if (!entry || entry.count === 0) {
      this.setModalStatus('import', '请选择包含图片的未回收集合。', 'error');
      return;
    }
    this.state.importModal.importing = true;
    this.setModalStatus('import', '正在读取原图…');
    try {
      await this.importWorkspaceCollection(collectionId, {
        onProgress: (text) => {
          if (this.state.importModal.open) this.setModalStatus('import', text);
        },
      });
    } finally {
      this.state.importModal.importing = false;
      this.emit();
    }
  }

  // -- workspace bridge: export --------------------------------------------

  private defaultExportTargetId(item: MaskImageItem | null): string {
    const sourceId = item?.source?.collectionId;
    if (!sourceId) return '';
    const targets = this.getExportTargetCollections();
    return targets.some((entry) => entry.id === sourceId) ? sourceId : '';
  }

  private defaultExportCollectionName(): string {
    const selected = this.getSelectedImage();
    const sourceName =
      selected?.source?.collectionName ||
      this.state.images.find((item) => item.source?.collectionName)?.source
        ?.collectionName ||
      'mask_desk';
    return defaultMaskedCollectionName(cleanCollectionName(sourceName));
  }

  private currentSingleKey(item: MaskImageItem | null = this.getSelectedImage()): string | null {
    if (!item || !item.loaded) return null;
    return singleUploadKey(
      this.host.workspaceId,
      this.state.exportModal.targetCollectionId || '',
      this.state.format,
      item.id
    );
  }

  private setExportProgress(
    visible: boolean,
    text = '',
    percent = 0
  ): void {
    const modal = this.state.exportModal;
    modal.progressVisible = visible;
    modal.progressText = text;
    modal.progressPercent = clamp(percent, 0, 100);
    this.emit();
  }

  private setExporting(exporting: boolean): void {
    this.state.exportModal.exporting = exporting;
    this.state.exporting = exporting;
    this.emit();
  }

  openExportModal(): void {
    if (this.getReadyCount() === 0) {
      this.toast('请先导入至少一张图片', true);
      return;
    }
    const modal = this.state.exportModal;
    modal.open = true;
    modal.resultKind = null;
    modal.progressVisible = false;
    modal.progressText = '';
    modal.progressPercent = 0;
    const run = modal.exportRun;
    if (run && run.collection) {
      modal.collectionName = run.name;
      modal.parentId = run.parentId;
    } else {
      modal.collectionName = this.defaultExportCollectionName();
    }
    modal.targetTouched = false;
    modal.targetCollectionId = this.defaultExportTargetId(this.getSelectedImage());
    modal.parentId = modal.parentId ?? null;
    const targets = this.getExportTargetCollections().length;
    this.setModalStatus(
      'export',
      targets > 0
        ? `已读取 ${targets} 个可导回集合（已过滤回收站、标注数据集与合并只读集合）。`
        : '当前没有可导回集合；可导回未归类，或先在素材库创建集合。'
    );
  }

  closeExportModal(): void {
    this.state.exportModal.open = false;
    this.emit();
  }

  setExportTargetId(targetCollectionId: string): void {
    const valid = this.getExportTargetCollections().some(
      (entry) => entry.id === targetCollectionId
    );
    this.state.exportModal.targetTouched = true;
    this.state.exportModal.targetCollectionId = valid ? targetCollectionId : '';
    this.emit();
  }

  setExportParentId(parentId: string | null): void {
    const valid =
      !parentId ||
      this.getExportParentCollections().some((entry) => entry.id === parentId);
    this.state.exportModal.parentId = valid ? parentId || null : null;
    this.emit();
  }

  setExportCollectionName(name: string): void {
    this.state.exportModal.collectionName = name;
    this.emit();
  }

  setExportDatasetType(datasetType: 'normal' | 't2i'): void {
    this.state.exportModal.datasetType = datasetType;
    this.emit();
  }

  getExportProgress(): {
    visible: boolean;
    text: string;
    percent: number;
  } | null {
    const modal = this.state.exportModal;
    if (!modal.progressVisible) return null;
    return {
      visible: true,
      text: modal.progressText,
      percent: modal.progressPercent,
    };
  }

  private exportItemsForScope(scope: 'current' | 'all'): MaskImageItem[] {
    if (scope === 'all') {
      return this.state.images.filter((item) => item.loaded);
    }
    const selected = this.getSelectedImage();
    return selected && selected.loaded ? [selected] : [];
  }

  private exportRunMatches(
    run: MaskExportRun | null,
    target: {
      workspaceId: string | null;
      parentId: string | null;
      name: string;
      format: MaskFormat;
      datasetType: 'normal' | 't2i';
    }
  ): boolean {
    return Boolean(
      run &&
        run.workspaceId === (target.workspaceId || 'default') &&
        (run.parentId || null) === (target.parentId || null) &&
        run.name === target.name &&
        run.format === target.format &&
        run.datasetType === target.datasetType
    );
  }

  getSingleExportButtonLabel(): string {
    const selected = this.getSelectedImage();
    const key = this.currentSingleKey(selected);
    const failure = this.state.exportModal.singleFailure;
    const singleFailed = Boolean(key && failure?.key === key);
    const singleUploaded = Boolean(
      key && this.state.exportModal.singleUploads.has(key)
    );
    if (singleFailed) return '重试导回当前图';
    if (singleUploaded) return '已导回（不重复上传）';
    return '导回当前图';
  }

  getBatchExportButtonLabel(): string {
    const run = this.state.exportModal.exportRun;
    const allItems = this.exportItemsForScope('all');
    const failures = run
      ? allItems.filter((item) => run.failures.has(item.id)).length
      : 0;
    if (failures > 0) return `重试失败项（${failures}）`;
    return '全部导回';
  }

  canStartAnotherBatch(): boolean {
    const modal = this.state.exportModal;
    const run = modal.exportRun;
    return Boolean(
      modal.resultKind === 'batch' &&
        run &&
        run.collection &&
        run.uploaded.size > 0 &&
        run.failures.size === 0 &&
        !modal.exporting
    );
  }

  /**
   * Build the unmasked base uploaded alongside maskData. Raster formats are
   * sent as-is; SVG sources are rasterized to PNG so the backend (which only
   * accepts raster image extensions) never stores SVG bytes under a .png name.
   */
  private async exportMaskBase(item: MaskImageItem): Promise<File | null> {
    const fileType = (item.file.type || '').toLowerCase();
    const supportedType =
      !fileType ||
      fileType === 'image/jpeg' ||
      fileType === 'image/jpg' ||
      fileType === 'image/png' ||
      fileType === 'image/webp';
    const supportedRaster =
      supportedType && /\.(jpe?g|png|webp)$/i.test(item.file.name);
    if (supportedRaster) return item.file;
    const canvas = renderItemCanvas({ ...item, effects: [] }, 'image/png');
    if (!canvas) return null;
    const blob = await canvasToBlob(canvas, 'image/png');
    const stem =
      (item.name || 'image').replace(/\.[^.]+$/, '').replace(/-masked$/i, '') ||
      'image';
    return new File([blob], `${stem}.png`, { type: 'image/png' });
  }

  async exportCurrentToWorkspace(): Promise<void> {
    const modal = this.state.exportModal;
    if (modal.exporting) return;
    const item = this.getSelectedImage();
    if (!item || !item.loaded) {
      this.setModalStatus('export', '请先选择一张已加载的图片', 'error');
      this.toast('请先选择一张已加载的图片', true);
      return;
    }
    const workspaceId = this.host.workspaceId;
    const targetCollectionId = modal.targetCollectionId || '';
    const format = this.state.format;
    const key = singleUploadKey(workspaceId, targetCollectionId, format, item.id);
    const existing = modal.singleUploads.get(key);
    if (existing) {
      modal.lastSingleKey = key;
      modal.singleFailure = null;
      modal.resultKind = 'single';
      modal.lastExportScope = 'current';
      this.emit();
      const label = existing.targetCollectionPath || this.getCollectionPath(existing.targetCollectionId);
      this.setModalStatus(
        'export',
        `这张图片已上传到「${label}」（新资产 ${existing.assetId}），未重复上传。切换目标集合或格式后可再次导回。`,
        'success'
      );
      this.toast('本次已上传，未重复上传');
      return;
    }

    this.setExporting(true);
    modal.lastSingleKey = key;
    modal.singleFailure = null;
    modal.resultKind = 'single';
    modal.lastExportScope = 'current';
    this.emit();
    this.setExportProgress(true, '正在准备导回…', 0);
    this.setModalStatus('export', '正在准备导回…');
    let targetPath = targetCollectionId
      ? this.getCollectionPath(targetCollectionId)
      : '未归类（不放入集合）';
    let uploadedEntry: MaskSingleUploadEntry | null = null;
    let failureMessage: string | null = null;
    try {
      const snapshot = await apiClient.getWorkspace();
      if (targetCollectionId) {
        const targetCollection = (snapshot.collections || []).find(
          (collection) => collection.id === targetCollectionId
        );
        if (!targetCollection || targetCollection.trashed) {
          throw new Error('目标集合不存在或已移入回收站，请刷新后重选');
        }
        if (targetCollection.datasetType === 'annotation') {
          throw new Error('标注数据集不支持直接上传素材');
        }
        if (
          targetCollection.sourceCollectionIds &&
          targetCollection.sourceCollectionIds.length > 0
        ) {
          throw new Error('合并数据集为只读视图，不能直接上传素材');
        }
        targetPath = collectionPathLabel(targetCollectionId, snapshot.collections);
      } else {
        targetPath = '未归类（不放入集合）';
      }
      const existingAssetIds = new Set(
        (snapshot.assets || []).map((asset) => asset.id)
      );
      modal.singleUploads.forEach((entry) => existingAssetIds.add(entry.assetId));
      if (modal.exportRun) {
        modal.exportRun.uploaded.forEach((entry) =>
          existingAssetIds.add(entry.assetId)
        );
      }
      const sourceAssetIds = new Set(
        [item.source?.assetId].filter((value): value is string => Boolean(value))
      );
      const filename = outputName(item, format);
      this.setExportProgress(true, `正在上传：${item.name}`, 40);
      const canvas = renderItemCanvas(item, format);
      if (!canvas) throw new Error('图片还没有准备好');
      const blob = await canvasToBlob(canvas, format);
      const file = new File([blob], filename, { type: format });
      const maskBase = await this.exportMaskBase(item);
      const payload = await apiClient.uploadAssets(
        [file],
        targetCollectionId || null,
        { maskData: cloneEffects(item.effects), maskBase }
      );
      const asset = payload?.assets?.[0];
      if (!asset || typeof asset.id !== 'string' || !asset.id) {
        throw new Error('工作区没有返回新 assetId');
      }
      if (
        sourceAssetIds.has(asset.id) ||
        existingAssetIds.has(asset.id) ||
        asset.id === item.source?.assetId
      ) {
        throw new Error('拒绝导回：上传返回了已有或来源资产 ID');
      }
      const returnedCollectionId = asset.collectionId || null;
      const expectedCollectionId = targetCollectionId || null;
      if (returnedCollectionId !== expectedCollectionId) {
        throw new Error(
          targetCollectionId
            ? '拒绝导回：资产没有进入所选目标集合'
            : '拒绝导回：未归类上传返回了集合 ID'
        );
      }
      uploadedEntry = {
        assetId: asset.id,
        filename,
        itemName: item.name,
        targetCollectionId,
        targetCollectionPath: targetPath,
        workspaceId: workspaceId || 'default',
        format,
      };
      modal.singleUploads.set(key, uploadedEntry);
      modal.singleFailure = null;
      this.host.onAssetsUploaded([asset]);
      this.setExportProgress(true, '上传完成', 100);
    } catch (error) {
      failureMessage = error instanceof Error ? error.message : '导回失败';
      modal.singleFailure = {
        key,
        targetCollectionId,
        targetCollectionPath: targetPath,
        filename: outputName(item, format),
        message: failureMessage,
      };
    } finally {
      this.setExporting(false);
      this.setExportProgress(false);
      modal.resultKind = 'single';
      this.emit();
      if (uploadedEntry) {
        this.setModalStatus(
          'export',
          `导回完成：已作为新资产上传到「${targetPath}」，原资产未修改。`,
          'success'
        );
        this.toast(`已作为新资产导回「${targetPath}」`);
        void this.host.onRefreshWorkspace();
      } else if (failureMessage) {
        this.setModalStatus(
          'export',
          `上传失败：${failureMessage}。可直接重试，不会创建集合。`,
          'error'
        );
        this.toast(failureMessage, true);
      }
    }
  }

  async exportAllToWorkspace(): Promise<void> {
    const modal = this.state.exportModal;
    if (modal.exporting) return;
    const workspaceId = this.host.workspaceId;
    const name = modal.collectionName.trim();
    if (!name) {
      this.setModalStatus('export', '请输入新集合名称', 'error');
      this.toast('请输入新集合名称', true);
      return;
    }
    const items = this.exportItemsForScope('all');
    if (items.length === 0) {
      this.setModalStatus('export', '没有可导出的已加载图片', 'error');
      this.toast('没有可导出的已加载图片', true);
      return;
    }
    const parentId = modal.parentId || null;
    const format = this.state.format;
    const datasetType = modal.datasetType;
    const target = {
      workspaceId,
      parentId,
      name,
      format,
      datasetType,
    };
    let run = modal.exportRun;
    const sameTarget = Boolean(run && run.collection && this.exportRunMatches(run, target));
    if (
      sameTarget &&
      run &&
      items.every((item) => run!.uploaded.has(item.id)) &&
      run.failures.size === 0
    ) {
      modal.resultKind = 'batch';
      modal.lastExportScope = 'all';
      this.emit();
      this.setModalStatus(
        'export',
        '本次已全部导回，不会重复创建集合或上传。如需再次导入，请点击“再次新建集合并导回”。',
        'success'
      );
      this.toast('本次已全部导回，未重复创建集合或上传');
      return;
    }

    if (sameTarget && run) {
      run.reused = true;
    } else {
      run = {
        workspaceId: workspaceId || 'default',
        parentId,
        name,
        format,
        datasetType,
        collection: null,
        collectionPath: '',
        uploaded: new Map(),
        failures: new Map(),
        sourceAssetIds: new Set(),
        sourceCollectionIds: new Set(),
        existingAssetIds: new Set(),
        reused: false,
      };
      modal.exportRun = run;
    }
    items.forEach((item) => {
      if (item.source?.assetId) run!.sourceAssetIds.add(item.source.assetId);
      if (item.source?.collectionId) run!.sourceCollectionIds.add(item.source.collectionId);
    });

    this.setExporting(true);
    modal.lastExportScope = 'all';
    modal.resultKind = 'batch';
    this.emit();
    this.setExportProgress(true, '正在准备导回…', 0);
    this.setModalStatus(
      'export',
      run.collection ? '正在复用本次已创建的新集合…' : '正在创建新集合…'
    );

    let creationError: Error | null = null;
    const newlyUploadedAssets: MediaAsset[] = [];
    try {
      if (!run.collection) {
        const snapshot = await apiClient.getWorkspace();
        const freshCollections = snapshot.collections || [];
        const existingIds = new Set(
          freshCollections.map((collection) => collection.id)
        );
        run.existingAssetIds = new Set(
          (snapshot.assets || []).map((asset) => asset.id)
        );
        items.forEach((item) => {
          if (item.source?.assetId) run!.sourceAssetIds.add(item.source.assetId);
          if (item.source?.collectionId) run!.sourceCollectionIds.add(item.source.collectionId);
        });
        const created = await this.host.createCollection(
          name,
          parentId,
          datasetType
        );
        if (!created || typeof created.id !== 'string' || !created.id) {
          throw new Error('创建工作区集合失败');
        }
        if (existingIds.has(created.id) || created.id === parentId) {
          throw new Error('拒绝导回：工作区返回了已存在的集合 ID');
        }
        if (run.sourceCollectionIds.has(created.id)) {
          throw new Error('拒绝导回：新集合 ID 与来源集合相同');
        }
        if ((created.parentId || null) !== parentId) {
          throw new Error('拒绝导回：新集合不在所选父路径下');
        }
        run.collection = created;
        run.collectionPath = collectionPathLabel(created.id, [
          ...freshCollections,
          created,
        ]);
        this.setModalStatus(
          'export',
          `已创建新集合「${run.collectionPath}」，开始上传打码结果…`
        );
      }

      for (let index = 0; index < items.length; index += 1) {
        const item = items[index];
        if (run.uploaded.has(item.id)) continue;
        const filename = outputName(item, format);
        this.setExportProgress(
          true,
          `正在上传 ${index + 1}/${items.length}：${item.name}`,
          Math.round((index / items.length) * 100)
        );
        try {
          const canvas = renderItemCanvas(item, format);
          if (!canvas) throw new Error('图片还没有准备好');
          const blob = await canvasToBlob(canvas, format);
          const file = new File([blob], filename, { type: format });
          const maskBase = await this.exportMaskBase(item);
          const payload = await apiClient.uploadAssets([file], run.collection.id, {
            maskData: cloneEffects(item.effects),
            maskBase,
          });
          const asset = payload?.assets?.[0];
          if (!asset || typeof asset.id !== 'string' || !asset.id) {
            throw new Error('工作区没有返回新 assetId');
          }
          if (
            run.sourceAssetIds.has(asset.id) ||
            run.existingAssetIds.has(asset.id) ||
            asset.id === item.source?.assetId
          ) {
            throw new Error('拒绝导回：上传返回了已有或来源资产 ID');
          }
          if (asset.collectionId && asset.collectionId !== run.collection.id) {
            throw new Error('拒绝导回：资产没有进入新集合');
          }
          if (!asset.collectionId) {
            throw new Error('拒绝导回：资产没有进入新集合');
          }
          run.uploaded.set(item.id, {
            assetId: asset.id,
            filename,
            itemName: item.name,
          } satisfies MaskUploadedEntry);
          run.existingAssetIds.add(asset.id);
          run.failures.delete(item.id);
          newlyUploadedAssets.push(asset);
          this.host.onAssetsUploaded([asset]);
        } catch (error) {
          run.failures.set(item.id, {
            filename,
            itemName: item.name,
            message: error instanceof Error ? error.message : String(error),
          } satisfies MaskUploadFailure);
        }
        this.setExportProgress(
          true,
          `已处理 ${index + 1}/${items.length}`,
          Math.round(((index + 1) / items.length) * 100)
        );
      }
    } catch (error) {
      creationError =
        error instanceof Error ? error : new Error(String(error) || '导回失败');
      this.setModalStatus('export', creationError.message || '导回失败', 'error');
      this.toast(creationError.message || '导回失败', true);
    } finally {
      this.setExporting(false);
      this.setExportProgress(false);
      this.emit();
      if (run.collection) {
        const failedCount = items.filter((item) => run!.failures.has(item.id)).length;
        if (!creationError) {
          if (failedCount === 0) {
            this.setModalStatus(
              'export',
              `导回完成：已向新集合上传 ${run.uploaded.size} 张，来源资产与来源集合未修改。`,
              'success'
            );
            this.toast(`已导回 ${run.uploaded.size} 张到新集合「${run.collection.name}」`);
          } else {
            this.setModalStatus(
              'export',
              `已成功 ${run.uploaded.size} 张，失败 ${failedCount} 张。重试会复用新集合 ID ${run.collection.id}，不会重复创建集合。`,
              'error'
            );
            this.toast(`部分导回失败（${failedCount} 张），可重试`, true);
          }
        }
        this.host.onRefreshWorkspace().catch(() => undefined);
      } else {
        modal.resultKind = null;
      }
    }
    void newlyUploadedAssets;
  }

  async startAnotherBatchExport(): Promise<void> {
    const modal = this.state.exportModal;
    const run = modal.exportRun;
    if (!run || !run.collection) return;
    const parentId = modal.parentId || null;
    const requested = modal.collectionName.trim() || run.name;
    const siblingCollections = [...this.host.collections];
    if (
      !siblingCollections.some((collection) => collection.id === run.collection?.id)
    ) {
      siblingCollections.push(run.collection);
    }
    modal.collectionName = uniqueLocalCollectionName(
      requested,
      parentId,
      siblingCollections
    );
    modal.exportRun = null;
    modal.resultKind = null;
    this.emit();
    this.setModalStatus(
      'export',
      '将创建另一个全新集合，之前的新集合保持不变。'
    );
    await this.exportAllToWorkspace();
  }
}

export function maskSourceLabel(source: MaskSourceInfo | null): string {
  if (!source) return '';
  return `LF · ${source.collectionName || source.collectionId || '工作区'}`;
}

export function maskSourceTooltip(source: MaskSourceInfo | null): string {
  if (!source) return '';
  return [
    'Latent Forge 工作区',
    source.collectionPath || source.collectionName || source.collectionId || '根',
    source.assetId || '',
  ]
    .filter(Boolean)
    .join(' · ');
}

export function effectStrengthText(effect: MaskEffect): string {
  if (effect.type === 'eraser') return '橡皮擦除';
  if (effect.mode === 'brush') {
    return `画笔 · 力度 ${effect.strength}`;
  }
  if (effect.type === 'mosaic') return `像素 ${effect.strength}`;
  if (effect.type === 'blur') return `模糊 ${effect.strength}`;
  if (effect.type === 'heart') return '实心贴纸';
  if (effect.mode === 'line') return '直线放置';
  return '实心条带';
}



export function maskFormatDimensions(width: number, height: number): string {
  return formatDimensions(width, height);
}

export function maskFormatBytes(bytes: number): string {
  return formatBytes(bytes);
}
