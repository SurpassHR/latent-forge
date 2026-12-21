export type OverrideDraftMap = Record<string, string>;

interface PushTrainDatasetPrefs {
  loraName?: string;
  loraVersion?: string;
  valCollectionId?: string;
  samplePrompts?: string[];
  trainMode?: 'auto' | 't2i' | 'i2i';
  family?: string;
  fizgigPreset?: string;
}

interface PushTrainPrefs {
  serverId?: string;
  rank?: number;
  epochs?: number;
  megapixels?: string;
  sampleAtFirst?: boolean;
  sampleMaxOutputs?: number;
  sampleEveryNEpochs?: number;
  fizgigPreset?: string;
  overridesDraft?: OverrideDraftMap;
  byDataset?: Record<string, PushTrainDatasetPrefs>;
}

const PUSH_TRAIN_PREFS_KEY = 'lf_push_train_prefs_v1';

const BOOL_OVERRIDE_KEYS = new Set([
  'ADAPTIVE_LR',
  'SAVE_STATE_ON_TRAIN_END',
  'SAVE_STATE',
  'ENABLE_CACHE',
]);

const INT_OVERRIDE_KEYS = new Set([
  'SEED',
  'BATCH_SIZE',
  'GRADIENT_ACCUMULATION',
  'SAVE_EVERY_N_EPOCHS',
  'KEEP_LAST_N_STATES',
  'SAMPLE_STEPS',
  'SAMPLE_SEED',
]);

const FLOAT_OVERRIDE_KEYS = new Set([
  'LEARNING_RATE',
  'MAX_GRAD_NORM',
  'NETWORK_ALPHA',
  'SAMPLE_CFG_SCALE',
]);

export function buildTypedOverrides(draft: OverrideDraftMap): Record<string, string | number | boolean> {
  const out: Record<string, string | number | boolean> = {};
  for (const [key, raw] of Object.entries(draft)) {
    const trimmed = String(raw ?? '').trim();
    if (!trimmed) continue;
    if (BOOL_OVERRIDE_KEYS.has(key)) {
      if (trimmed === 'true' || trimmed === '1') out[key] = true;
      else if (trimmed === 'false' || trimmed === '0') out[key] = false;
      continue;
    }
    if (INT_OVERRIDE_KEYS.has(key)) {
      const n = Number(trimmed);
      if (Number.isFinite(n)) out[key] = Math.round(n);
      continue;
    }
    if (FLOAT_OVERRIDE_KEYS.has(key)) {
      const n = Number(trimmed);
      if (Number.isFinite(n)) out[key] = n;
      continue;
    }
    out[key] = trimmed;
  }
  return out;
}


export function loadPushTrainPrefs(): PushTrainPrefs {
  try {
    const raw = window.localStorage.getItem(PUSH_TRAIN_PREFS_KEY);
    if (!raw) return {};
    const parsed = JSON.parse(raw);
    return parsed && typeof parsed === 'object' ? (parsed as PushTrainPrefs) : {};
  } catch {
    return {};
  }
}

export function savePushTrainPrefs(next: PushTrainPrefs): void {
  try {
    window.localStorage.setItem(PUSH_TRAIN_PREFS_KEY, JSON.stringify(next));
  } catch {
    // ignore storage quota / private mode errors
  }
}


export function parseSamplePromptsText(value: string): string[] {
  return value
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean);
}
