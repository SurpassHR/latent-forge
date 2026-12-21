import type {
  AnnotationGeometry,
  PrivacyDetectionGeometry,
  PrivacyDetectionItem,
} from '../../types/flow';

export interface OverlayItem {
  key: string;
  label: string;
  confidence: number | null;
  geometry: AnnotationGeometry | PrivacyDetectionGeometry;
  selected?: boolean;
  reviewed?: boolean;
  onClick?: () => void;
}

export interface OverlayRect {
  left: number;
  top: number;
  width: number;
  height: number;
}

export type DetectionEdits = Record<string, { deleted?: boolean; reviewed?: boolean }>;

export interface VisibleDetection {
  key: string;
  det: PrivacyDetectionItem;
  index: number;
  deleted: boolean;
  reviewed: boolean;
}

export interface KeptDetectionItem {
  key: string;
  assetId: string;
  label: string;
  geometry: AnnotationGeometry;
  confidence: number | null;
  model: string;
  reviewed: boolean;
}

export interface KeptDetections {
  items: KeptDetectionItem[];
  unsaveable: number;
}

export interface LocalImageItem {
  id: string;
  file: File;
  previewUrl: string;
}

export interface CollectionOption {
  id: string;
  label: string;
  name: string;
}
