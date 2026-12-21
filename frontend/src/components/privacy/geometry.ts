import type {
  AnnotationGeometry,
  PrivacyDetectionGeometry,
  PrivacyDetectionItem,
} from '../../types/flow';

function clamp01(value: number): number {
  if (!Number.isFinite(value)) return 0;
  return Math.max(0, Math.min(1, value));
}

function toAnnotationGeometry(det: PrivacyDetectionItem): AnnotationGeometry | null {
  const geometry = det?.geometry;
  if (
    geometry?.kind === 'seg' &&
    Array.isArray(geometry.points) &&
    geometry.points.length >= 3
  ) {
    const points = geometry.points
      .filter((point) => Array.isArray(point) && point.length >= 2)
      .map(
        ([x, y]) =>
          [clamp01(Number(x)), clamp01(Number(y))] as [number, number]
      );
    if (points.length >= 3) return { kind: 'seg', points };
  }
  const bbox = det?.bbox || { x: 0, y: 0, width: 0, height: 0 };
  const x = clamp01(Number(geometry?.x ?? bbox.x ?? 0));
  const y = clamp01(Number(geometry?.y ?? bbox.y ?? 0));
  const rawWidth = clamp01(Number(geometry?.width ?? bbox.width ?? 0));
  const rawHeight = clamp01(Number(geometry?.height ?? bbox.height ?? 0));
  const width = Math.min(rawWidth, 1 - x);
  const height = Math.min(rawHeight, 1 - y);
  if (!(width > 0) || !(height > 0)) return null;
  return { kind: 'bbox', x, y, w: width, h: height };
}

function toOverlayGeometry(
  det: PrivacyDetectionItem
): AnnotationGeometry | PrivacyDetectionGeometry {
  const geometry = det?.geometry;
  if (
    geometry?.kind === 'seg' &&
    Array.isArray(geometry.points) &&
    geometry.points.length >= 3
  ) {
    return { kind: 'seg', points: geometry.points };
  }
  const bbox = det?.bbox || { x: 0, y: 0, width: 0, height: 0 };
  return {
    kind: 'bbox',
    x: Number(geometry?.x ?? bbox.x ?? 0),
    y: Number(geometry?.y ?? bbox.y ?? 0),
    width: Number(geometry?.width ?? bbox.width ?? 0),
    height: Number(geometry?.height ?? bbox.height ?? 0),
  };
}

function annotationBBox(
  geometry: AnnotationGeometry | PrivacyDetectionGeometry
): { x: number; y: number; w: number; h: number } | null {
  if (!geometry) return null;
  if (geometry.kind === 'seg') {
    const points = geometry.points;
    if (!Array.isArray(points) || points.length < 3) return null;
    const xs = points.map(([x]) => clamp01(Number(x)));
    const ys = points.map(([, y]) => clamp01(Number(y)));
    const x = Math.min(...xs);
    const y = Math.min(...ys);
    const w = Math.max(...xs) - x;
    const h = Math.max(...ys) - y;
    if (!(w > 0) || !(h > 0)) return null;
    return { x, y, w, h };
  }
  const raw = geometry as {
    x?: number;
    y?: number;
    w?: number;
    h?: number;
    width?: number;
    height?: number;
  };
  const x = clamp01(Number(raw.x ?? 0));
  const y = clamp01(Number(raw.y ?? 0));
  const w = Math.min(clamp01(Number(raw.w ?? raw.width ?? 0)), 1 - x);
  const h = Math.min(clamp01(Number(raw.h ?? raw.height ?? 0)), 1 - y);
  if (!(w > 0) || !(h > 0)) return null;
  return { x, y, w, h };
}

export { clamp01, toAnnotationGeometry, toOverlayGeometry, annotationBBox };
