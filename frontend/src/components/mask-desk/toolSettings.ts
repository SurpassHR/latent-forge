import {
  BAR_WIDTH_MAX,
  BAR_WIDTH_MIN,
  BRUSH_SIZE_MAX,
  BRUSH_SIZE_MIN,
  TOOLS,
  clamp,
  normalizeHexColor,
} from './engine';
import type { MaskEditMode, MaskToolId } from './types';

export interface MaskToolSettings {
  mode: MaskEditMode;
  tool: MaskToolId;
  strengths: Record<MaskToolId, number>;
  brushSizes: { mosaic: number; blur: number; eraser: number };
  barWidth: number;
  heartColor: string;
  barColor: string;
  randomColorModes: { heart: boolean; bar: boolean };
}

const STORAGE_KEY = 'latent-forge.mask-tool-settings.v1';
const TOOL_ORDER: MaskToolId[] = ['mosaic', 'blur', 'heart', 'bar', 'eraser'];

type SettingsListener = (settings: MaskToolSettings, origin?: object) => void;
const listeners = new Set<SettingsListener>();

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function clampNumber(value: unknown, min: number, max: number, fallback: number): number {
  if (typeof value !== 'number' || !Number.isFinite(value)) return fallback;
  return clamp(value, min, max);
}

export function defaultMaskToolSettings(): MaskToolSettings {
  return {
    mode: 'brush',
    tool: 'mosaic',
    strengths: {
      mosaic: TOOLS.mosaic.defaultStrength,
      blur: TOOLS.blur.defaultStrength,
      heart: TOOLS.heart.defaultStrength,
      bar: TOOLS.bar.defaultStrength,
      eraser: TOOLS.eraser.defaultStrength,
    },
    brushSizes: { mosaic: 56, blur: 72, eraser: 56 },
    barWidth: 28,
    heartColor: '#ff0000',
    barColor: '#000000',
    randomColorModes: { heart: false, bar: false },
  };
}

export function sanitizeMaskToolSettings(
  input: unknown,
  fallback: MaskToolSettings = defaultMaskToolSettings()
): MaskToolSettings {
  if (!isRecord(input)) return fallback;
  const strengths = isRecord(input.strengths) ? input.strengths : {};
  const brushSizes = isRecord(input.brushSizes) ? input.brushSizes : {};
  const randomColorModes = isRecord(input.randomColorModes)
    ? input.randomColorModes
    : {};

  return {
    mode: input.mode === 'brush' || input.mode === 'cursor' ? input.mode : fallback.mode,
    tool: TOOL_ORDER.includes(input.tool as MaskToolId)
      ? (input.tool as MaskToolId)
      : fallback.tool,
    strengths: {
      mosaic: clampNumber(strengths.mosaic, 10, 100, fallback.strengths.mosaic),
      blur: clampNumber(strengths.blur, 10, 100, fallback.strengths.blur),
      heart: clampNumber(strengths.heart, 10, 100, fallback.strengths.heart),
      bar: clampNumber(strengths.bar, 10, 100, fallback.strengths.bar),
      eraser: clampNumber(strengths.eraser, 10, 100, fallback.strengths.eraser),
    },
    brushSizes: {
      mosaic: clampNumber(
        brushSizes.mosaic,
        BRUSH_SIZE_MIN,
        BRUSH_SIZE_MAX,
        fallback.brushSizes.mosaic
      ),
      blur: clampNumber(
        brushSizes.blur,
        BRUSH_SIZE_MIN,
        BRUSH_SIZE_MAX,
        fallback.brushSizes.blur
      ),
      eraser: clampNumber(
        brushSizes.eraser,
        BRUSH_SIZE_MIN,
        BRUSH_SIZE_MAX,
        fallback.brushSizes.eraser
      ),
    },
    barWidth: clampNumber(
      input.barWidth,
      BAR_WIDTH_MIN,
      BAR_WIDTH_MAX,
      fallback.barWidth
    ),
    heartColor: normalizeHexColor(input.heartColor, fallback.heartColor),
    barColor: normalizeHexColor(input.barColor, fallback.barColor),
    randomColorModes: {
      heart:
        typeof randomColorModes.heart === 'boolean'
          ? randomColorModes.heart
          : fallback.randomColorModes.heart,
      bar:
        typeof randomColorModes.bar === 'boolean'
          ? randomColorModes.bar
          : fallback.randomColorModes.bar,
    },
  };
}

export function loadMaskToolSettings(): MaskToolSettings {
  const defaults = defaultMaskToolSettings();
  if (typeof window === 'undefined') return defaults;
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    if (!raw) return defaults;
    return sanitizeMaskToolSettings(JSON.parse(raw), defaults);
  } catch {
    return defaults;
  }
}

export function saveMaskToolSettings(
  settings: MaskToolSettings,
  origin?: object
): void {
  const sanitized = sanitizeMaskToolSettings(settings);
  if (typeof window !== 'undefined') {
    try {
      window.localStorage.setItem(STORAGE_KEY, JSON.stringify(sanitized));
    } catch {
      // localStorage may be unavailable or full; keep in-memory settings.
    }
  }
  listeners.forEach((listener) => {
    try {
      listener(sanitized, origin);
    } catch {
      // A listener error must not break toolbar interactions.
    }
  });
}

export function subscribeMaskToolSettings(listener: SettingsListener): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}
