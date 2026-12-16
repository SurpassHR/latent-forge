import type { StudioDensity, StudioTheme } from '@xmsthc/studio-ui';
import { normalizeCropAspectSetting, type CropAspectSetting } from '../lib/crop';

const LEGACY_UI_KEY = 'lora-studio-ui';
const INSPECTOR_KEY = 'lora-studio-inspector';
const WORKSPACE_KEY = 'lora-studio-workspace';

interface LegacyUiState {
  theme?: string;
  density?: string;
  inspectorOpen?: boolean;
  inspectorPinned?: boolean;
  cropAspect?: number;
}

export interface InitialUiState {
  theme: StudioTheme;
  density: StudioDensity;
  cropAspect?: CropAspectSetting;
}

export function migrateLegacyUiState(storage: Storage = window.localStorage): InitialUiState {
  const fallback: InitialUiState = { theme: 'dark', density: 'comfortable' };
  try {
    const raw = storage.getItem(LEGACY_UI_KEY);
    if (!raw) return fallback;
    const parsed = JSON.parse(raw) as LegacyUiState & { state?: LegacyUiState };
    const legacy = parsed.state ?? parsed;
    const theme = legacy.theme === 'light' ? 'light' : 'dark';
    const density = legacy.density === 'compact' ? 'compact' : 'comfortable';

    if (!storage.getItem(INSPECTOR_KEY) && typeof legacy.inspectorOpen === 'boolean') {
      storage.setItem(INSPECTOR_KEY, JSON.stringify({
        open: legacy.inspectorOpen,
        pinned: Boolean(legacy.inspectorPinned),
      }));
    }

    let cropAspect: CropAspectSetting | undefined;
    if (!storage.getItem(WORKSPACE_KEY) && typeof legacy.cropAspect === 'number' && Number.isFinite(legacy.cropAspect)) {
      cropAspect = normalizeCropAspectSetting(legacy.cropAspect);
      storage.setItem(WORKSPACE_KEY, JSON.stringify({ state: { cropAspect }, version: 1 }));
    }

    return { theme, density, cropAspect };
  } catch {
    return fallback;
  }
}
