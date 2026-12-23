import type { CollectionItem } from '../../types/flow';

export type MaskToolId = 'mosaic' | 'blur' | 'heart' | 'bar' | 'eraser';
export type MaskEditMode = 'brush' | 'cursor';
export type MaskFormat = 'image/png' | 'image/jpeg';
export type MaskEffectMode = 'brush' | 'line' | 'rect';
export type MaskExportFormat = 'png' | 'jpeg';

export interface MaskPoint {
  x: number;
  y: number;
}

export interface MaskTransform {
  centerX: number;
  centerY: number;
  scaleX: number;
  scaleY: number;
  rotation: number;
}

export interface MaskEffect {
  id: string;
  type: MaskToolId;
  mode?: MaskEffectMode;
  x?: number;
  y?: number;
  w?: number;
  h?: number;
  points?: MaskPoint[];
  radius?: number;
  strength: number;
  opacity?: number;
  color?: string;
  start?: MaskPoint;
  end?: MaskPoint;
  width?: number;
  transform?: MaskTransform;
}

export interface MaskHistory {
  past: MaskEffect[][];
  future: MaskEffect[][];
}

export interface MaskSourceInfo {
  assetId?: string;
  collectionId?: string | null;
  collectionName?: string;
  collectionPath?: string;
  originalFilename?: string;
  dimensions?: string | null;
  workspaceId?: string | null;
  variant?: 'current' | 'orig' | 'mask-base';
  localPath?: string;
}

export interface MaskImageItem {
  id: string;
  key: string;
  name: string;
  path: string;
  file: File;
  url: string;
  size: number;
  width: number;
  height: number;
  loaded: boolean;
  img: HTMLImageElement | null;
  source: MaskSourceInfo | null;
  effects: MaskEffect[];
  history: MaskHistory;
  order: number;
}

export interface MaskInputFile extends File {
  maskSource?: MaskSourceInfo;
  maskRelativePath?: string;
  maskEffects?: MaskEffect[];
}

export interface MaskViewport {
  x: number;
  y: number;
  width: number;
  height: number;
  scale: number;
}

export interface MaskSurface {
  width: number;
  height: number;
  dpr: number;
}

export interface MaskSingleUploadEntry {
  assetId: string;
  filename: string;
  itemName: string;
  targetCollectionId: string;
  targetCollectionPath: string;
  workspaceId: string;
  format: MaskFormat;
}

export interface MaskSingleUploadFailure {
  key: string;
  targetCollectionId: string;
  targetCollectionPath: string;
  filename: string;
  message: string;
}

export interface MaskUploadedEntry {
  assetId: string;
  filename: string;
  itemName: string;
}

export interface MaskUploadFailure {
  filename: string;
  itemName: string;
  message: string;
}

export interface MaskExportRun {
  workspaceId: string;
  parentId: string | null;
  name: string;
  format: MaskFormat;
  datasetType: 'normal' | 't2i';
  collection: CollectionItem | null;
  collectionPath: string;
  uploaded: Map<string, MaskUploadedEntry>;
  failures: Map<string, MaskUploadFailure>;
  sourceAssetIds: Set<string>;
  sourceCollectionIds: Set<string>;
  existingAssetIds: Set<string>;
  reused: boolean;
}

export interface MaskDeskSeed {
  nonce: number;
  collectionId?: string | null;
  assetIds?: string[];
}

export type MaskStatusTone = 'normal' | 'error' | 'success';

export interface MaskStatus {
  text: string;
  tone: MaskStatusTone;
}
