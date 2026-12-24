import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { apiClient } from '../services/apiClient';
import type {
  ServerInstance,
  TrainingAdvancedField,
  TrainingFamilyOption,
  TrainingTemplate,
  TrainingTemplateInput,
} from '../types/flow';
import { FilterSelect } from './FilterSelect';
import { MaterialIcon } from './MaterialIcon';
import { MonacoJsonEditor } from './MonacoJsonEditor';

const MP_CHOICES = ['0.25', '0.37', '0.5', '0.75', '1.0', '1.05', '1.5', '2.0', '2.4', '3.0', '4.2'];
const MP_LABELS: Record<string, string> = {
  '0.25': '0.25 MP (~496px)',
  '0.37': '0.37 MP (~608px)',
  '0.5': '0.5 MP (~704px)',
  '0.75': '0.75 MP (~864px)',
  '1.0': '1.0 MP (~992px · 标准)',
  '1.05': '1.05 MP (1024px)',
  '1.5': '1.5 MP (~1224px)',
  '2.0': '2.0 MP (~1414px)',
  '2.4': '2.4 MP (1536px)',
  '3.0': '3.0 MP (~1732px)',
  '4.2': '4.2 MP (2048px · 高显存)',
};
const FALLBACK_FAMILIES: TrainingFamilyOption[] = [
  { key: 'moss_image', displayName: 'MOSS-Image', supportsEdit: true, defaultMode: 'i2i', megapixelChoices: MP_CHOICES, defaultSampleAtFirst: false },
  { key: 'krea2', displayName: 'Krea 2', supportsEdit: false, defaultMode: 't2i', megapixelChoices: MP_CHOICES, defaultSampleAtFirst: false },
  { key: 'qwen_image21', displayName: 'Qwen Image 2.1', supportsEdit: true, defaultMode: 't2i', megapixelChoices: MP_CHOICES, defaultSampleAtFirst: false },
  { key: 'minimax_image', displayName: 'MiniMax H3 Image', supportsEdit: true, defaultMode: 't2i', megapixelChoices: MP_CHOICES, defaultSampleAtFirst: false },
  { key: 'klein', displayName: 'Klein 9B', supportsEdit: true, defaultMode: 't2i', megapixelChoices: MP_CHOICES, defaultSampleAtFirst: false },
  { key: 'flux3', displayName: 'Flux 3 Image Klein', supportsEdit: true, defaultMode: 't2i', megapixelChoices: MP_CHOICES, defaultSampleAtFirst: false },
];
const MODE_LABELS: Record<TrainingTemplate['trainMode'], string> = {
  auto: '自动',
  t2i: 'T2I',
  i2i: 'I2I',
};
const OVERRIDE_KEY_RE = /^[A-Za-z][A-Za-z0-9_]{0,63}$/;
const DEFAULT_PRECISION_CHOICES = ['auto', 'bf16', 'int8', 'nf4', 'hqq'];

type OverrideValueType = 'string' | 'number' | 'boolean';
type TemplateEditorMode = 'ui' | 'editor';
type AdvancedGroupKey = 'optimizer' | 'memory' | 'save' | 'sample';

interface CoreOverrideField {
  key: string;
  label: string;
  group: AdvancedGroupKey;
  type: OverrideValueType;
  placeholder?: string;
}

const CORE_OVERRIDE_FIELDS: CoreOverrideField[] = [
  { key: 'LEARNING_RATE', label: '学习率 (LR)', group: 'optimizer', type: 'number', placeholder: '如 1e-4' },
  { key: 'ADAPTIVE_LR', label: '自适应学习率', group: 'optimizer', type: 'boolean' },
  { key: 'MAX_GRAD_NORM', label: '梯度裁剪 (Max Grad Norm)', group: 'optimizer', type: 'number', placeholder: '如 1.0' },
  { key: 'SEED', label: '随机种子 (Seed)', group: 'optimizer', type: 'number', placeholder: '随机' },
  { key: 'NETWORK_ALPHA', label: 'Network Alpha', group: 'memory', type: 'number', placeholder: '如 16' },
  { key: 'BATCH_SIZE', label: 'Batch Size', group: 'memory', type: 'number', placeholder: '如 1' },
  { key: 'GRADIENT_ACCUMULATION', label: '梯度累积', group: 'memory', type: 'number', placeholder: '如 1' },
  { key: 'FAMILY_PRECISION', label: '基座精度', group: 'memory', type: 'string' },
  { key: 'SAVE_EVERY_N_EPOCHS', label: '每 N Epoch 保存 LoRA', group: 'save', type: 'number', placeholder: '如 1' },
  { key: 'KEEP_LAST_N_STATES', label: '保留最近 N 个 State', group: 'save', type: 'number', placeholder: '如 3' },
  { key: 'SAVE_STATE_ON_TRAIN_END', label: '结束时保存可续训 State', group: 'save', type: 'boolean' },
  { key: 'SAMPLE_STEPS', label: '采样步数 (Steps)', group: 'sample', type: 'number', placeholder: '如 28' },
  { key: 'SAMPLE_CFG_SCALE', label: 'CFG Scale', group: 'sample', type: 'number', placeholder: '如 4.0' },
  { key: 'SAMPLE_SEED', label: '采样种子', group: 'sample', type: 'number', placeholder: '如 1234' },
];
const CORE_OVERRIDE_KEYS = new Set(CORE_OVERRIDE_FIELDS.map((field) => field.key));
const CORE_OVERRIDE_BY_KEY = new Map(CORE_OVERRIDE_FIELDS.map((field) => [field.key, field]));
const ADVANCED_GROUP_LABELS: Record<AdvancedGroupKey, string> = {
  optimizer: '优化器与学习率',
  memory: 'LoRA 与 Batch / 显存',
  save: '保存与续训 Checkpoint',
  sample: '验证采样细节',
};

interface TemplateDraft {
  name: string;
  description: string;
  family: string;
  trainMode: TrainingTemplate['trainMode'];
  rank: number;
  epochs: number;
  megapixels: string;
  serverId: string;
  loraBase: string;
  loraVersion: string;
  preset: string;
  overrides: Record<string, string>;
  overrideTypes: Record<string, OverrideValueType>;
  sampleAtFirst: boolean;
  shutdownAfterTrain: boolean;
  sampleMaxOutputs: number;
  sampleEveryNEpochs: number;
}

function formatDefaultValue(value: unknown, fallback = '远端'): string {
  if (value === undefined || value === null || value === '') return fallback;
  if (typeof value === 'boolean') return value ? '开启' : '关闭';
  return String(value);
}

function overridesToDraft(overrides: TrainingTemplate['overrides']): {
  values: Record<string, string>;
  types: Record<string, OverrideValueType>;
} {
  const values: Record<string, string> = {};
  const types: Record<string, OverrideValueType> = {};
  for (const [key, value] of Object.entries(overrides || {})) {
    if (typeof value === 'boolean') {
      values[key] = value ? 'true' : 'false';
      types[key] = 'boolean';
    } else if (typeof value === 'number') {
      values[key] = String(value);
      types[key] = 'number';
    } else if (value !== undefined && value !== null && String(value).trim() !== '') {
      values[key] = String(value);
      types[key] = 'string';
    }
  }
  return { values, types };
}

function defaultDraft(servers: ServerInstance[]): TemplateDraft {
  const firstTrainServer =
    servers.find((s) => s.kind === 'modal') ||
    servers.find((s) => s.kind === 'fizgig') ||
    servers.find((s) => s.kind === 'colab');
  return {
    name: '',
    description: '',
    family: 'krea2',
    trainMode: 'auto',
    rank: 16,
    epochs: 20,
    megapixels: '1.0',
    serverId: firstTrainServer?.id || '',
    loraBase: '',
    loraVersion: 'v1',
    preset: '',
    overrides: {},
    overrideTypes: {},
    sampleAtFirst: false,
    shutdownAfterTrain: false,
    sampleMaxOutputs: 6,
    sampleEveryNEpochs: 0,
  };
}

function draftFromTemplate(template: TrainingTemplate): TemplateDraft {
  const converted = overridesToDraft(template.overrides || {});
  return {
    name: template.name,
    description: template.description || '',
    family: template.family || 'krea2',
    trainMode: template.trainMode || 'auto',
    rank: template.rank,
    epochs: template.epochs,
    megapixels: template.megapixels || '1.0',
    serverId: template.serverId || '',
    loraBase: template.loraBase || '',
    loraVersion: template.loraVersion || 'v1',
    preset: template.preset || '',
    overrides: converted.values,
    overrideTypes: converted.types,
    sampleAtFirst: Boolean(template.sampleAtFirst),
    shutdownAfterTrain: Boolean(template.shutdownAfterTrain),
    sampleMaxOutputs: template.sampleMaxOutputs || 6,
    sampleEveryNEpochs: template.sampleEveryNEpochs || 0,
  };
}

function draftFromPayload(payload: TrainingTemplateInput): TemplateDraft {
  const converted = overridesToDraft(payload.overrides || {});
  return {
    name: payload.name,
    description: payload.description || '',
    family: payload.family || 'krea2',
    trainMode: payload.trainMode || 'auto',
    rank: payload.rank,
    epochs: payload.epochs,
    megapixels: payload.megapixels || '1.0',
    serverId: payload.serverId || '',
    loraBase: payload.loraBase || '',
    loraVersion: payload.loraVersion || 'v1',
    preset: payload.preset || '',
    overrides: converted.values,
    overrideTypes: converted.types,
    sampleAtFirst: Boolean(payload.sampleAtFirst),
    shutdownAfterTrain: Boolean(payload.shutdownAfterTrain),
    sampleMaxOutputs: payload.sampleMaxOutputs || 6,
    sampleEveryNEpochs: payload.sampleEveryNEpochs || 0,
  };
}

function normalizeTemplatePayload(raw: unknown): TrainingTemplateInput {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) {
    throw new Error('模板配置必须是 JSON 对象');
  }
  const obj = raw as Record<string, unknown>;
  const name = typeof obj.name === 'string' ? obj.name.trim() : '';
  if (!name) throw new Error('模板名称不能为空');
  const textOf = (value: unknown, fallback = ''): string => {
    if (value === undefined || value === null) return fallback;
    return String(value).trim();
  };
  const modeRaw =
    obj.trainMode === undefined || obj.trainMode === null || obj.trainMode === ''
      ? 'auto'
      : String(obj.trainMode).trim().toLowerCase();
  if (modeRaw !== 'auto' && modeRaw !== 't2i' && modeRaw !== 'i2i') {
    throw new Error('trainMode 只能是 auto / t2i / i2i');
  }
  const intOf = (
    value: unknown,
    fallback: number,
    min: number,
    max: number,
    label: string
  ): number => {
    if (value === undefined || value === null || value === '') return fallback;
    const num = Number(value);
    if (!Number.isFinite(num)) throw new Error(`${label} 必须是数字`);
    return Math.max(min, Math.min(max, Math.round(num)));
  };
  const boolOf = (value: unknown, label: string): boolean => {
    if (value === undefined || value === null) return false;
    if (typeof value !== 'boolean') throw new Error(`${label} 必须是 true / false`);
    return value;
  };

  const overrides: TrainingTemplate['overrides'] = {};
  if (obj.overrides !== undefined && obj.overrides !== null) {
    if (typeof obj.overrides !== 'object' || Array.isArray(obj.overrides)) {
      throw new Error('overrides 必须是 JSON 对象');
    }
    const entries = Object.entries(obj.overrides as Record<string, unknown>);
    if (entries.length > 64) throw new Error('高级参数最多 64 项');
    for (const [key, value] of entries) {
      if (!OVERRIDE_KEY_RE.test(key)) {
        throw new Error(`高级参数名无效：${key}（需以字母开头，仅含字母、数字、下划线）`);
      }
      if (typeof value === 'string') {
        const trimmed = value.trim();
        if (trimmed) overrides[key] = trimmed;
        continue;
      }
      if (typeof value === 'boolean') {
        overrides[key] = value;
        continue;
      }
      if (typeof value === 'number') {
        if (!Number.isFinite(value)) throw new Error(`高级参数 ${key} 不是有效数字`);
        overrides[key] = value;
        continue;
      }
      throw new Error(`高级参数 ${key} 只能是字符串、数字或布尔值`);
    }
  }

  return {
    name,
    description: typeof obj.description === 'string' ? obj.description.trim() : '',
    family: textOf(obj.family, 'krea2') || 'krea2',
    trainMode: modeRaw,
    rank: intOf(obj.rank, 16, 1, 128, 'rank'),
    epochs: intOf(obj.epochs, 20, 1, 200, 'epochs'),
    megapixels: textOf(obj.megapixels, '1.0') || '1.0',
    serverId: textOf(obj.serverId, ''),
    loraBase: textOf(obj.loraBase, ''),
    loraVersion: textOf(obj.loraVersion, 'v1') || 'v1',
    preset: textOf(obj.preset, ''),
    overrides,
    sampleAtFirst: boolOf(obj.sampleAtFirst, 'sampleAtFirst'),
    shutdownAfterTrain: boolOf(obj.shutdownAfterTrain, 'shutdownAfterTrain'),
    sampleMaxOutputs: intOf(obj.sampleMaxOutputs, 6, 1, 24, 'sampleMaxOutputs'),
    sampleEveryNEpochs: intOf(obj.sampleEveryNEpochs, 0, 0, 50, 'sampleEveryNEpochs'),
  };
}

function buildDraftOverrides(draft: TemplateDraft, strict: boolean): TrainingTemplate['overrides'] {
  const out: TrainingTemplate['overrides'] = {};
  for (const [key, raw] of Object.entries(draft.overrides)) {
    const text = String(raw ?? '').trim();
    if (!text) continue;
    if (!OVERRIDE_KEY_RE.test(key)) {
      if (strict) throw new Error(`高级参数名无效：${key}`);
      continue;
    }
    const type = draft.overrideTypes[key] || 'string';
    if (type === 'boolean') {
      if (text === 'true') out[key] = true;
      else if (text === 'false') out[key] = false;
      else if (strict) throw new Error(`高级参数 ${key} 需为 true 或 false`);
      else out[key] = text;
    } else if (type === 'number') {
      const num = Number(text);
      if (Number.isFinite(num)) out[key] = num;
      else if (strict) throw new Error(`高级参数 ${key} 需为有效数字`);
      else out[key] = text;
    } else {
      out[key] = text;
    }
  }
  return out;
}

function draftToTemplatePayload(draft: TemplateDraft, strict = true): TrainingTemplateInput {
  if (!strict) {
    return {
      name: draft.name.trim(),
      description: draft.description.trim(),
      family: draft.family.trim() || 'krea2',
      trainMode: draft.trainMode,
      rank: Math.max(1, Math.min(128, Math.round(Number(draft.rank) || 16))),
      epochs: Math.max(1, Math.min(200, Math.round(Number(draft.epochs) || 20))),
      megapixels: draft.megapixels.trim() || '1.0',
      serverId: draft.serverId.trim(),
      loraBase: draft.loraBase.trim(),
      loraVersion: draft.loraVersion.trim() || 'v1',
      preset: draft.preset.trim(),
      overrides: buildDraftOverrides(draft, false),
      sampleAtFirst: Boolean(draft.sampleAtFirst),
      shutdownAfterTrain: Boolean(draft.shutdownAfterTrain),
      sampleMaxOutputs: Math.max(1, Math.min(24, Math.round(Number(draft.sampleMaxOutputs) || 6))),
      sampleEveryNEpochs: Math.max(
        0,
        Math.min(50, Math.round(Number(draft.sampleEveryNEpochs) || 0))
      ),
    };
  }
  return normalizeTemplatePayload({
    name: draft.name,
    description: draft.description,
    family: draft.family,
    trainMode: draft.trainMode,
    rank: draft.rank,
    epochs: draft.epochs,
    megapixels: draft.megapixels,
    serverId: draft.serverId,
    loraBase: draft.loraBase,
    loraVersion: draft.loraVersion,
    preset: draft.preset,
    overrides: buildDraftOverrides(draft, true),
    sampleAtFirst: draft.sampleAtFirst,
    shutdownAfterTrain: draft.shutdownAfterTrain,
    sampleMaxOutputs: draft.sampleMaxOutputs,
    sampleEveryNEpochs: draft.sampleEveryNEpochs,
  });
}

function parseTemplateEditorText(text: string): TrainingTemplateInput {
  let parsed: unknown;
  try {
    parsed = JSON.parse(text);
  } catch (err) {
    const detail = err instanceof Error ? err.message : String(err);
    throw new Error(`配置 JSON 语法错误：${detail}`);
  }
  return normalizeTemplatePayload(parsed);
}

function inferSchemaFieldType(field: TrainingAdvancedField): OverrideValueType {
  if (field.kind === 'check') return 'boolean';
  if (/int|float|number/i.test(field.kind)) return 'number';
  if (typeof field.default === 'boolean') return 'boolean';
  if (typeof field.default === 'number') return 'number';
  return 'string';
}

function formatUpdatedAt(ts: number): string {
  if (!Number.isFinite(ts) || ts <= 0) return '';
  const diff = Date.now() - ts;
  const min = Math.floor(diff / 60000);
  if (min < 1) return '刚刚更新';
  if (min < 60) return `${min} 分钟前更新`;
  const hours = Math.floor(min / 60);
  if (hours < 24) return `${hours} 小时前更新`;
  const days = Math.floor(hours / 24);
  if (days < 7) return `${days} 天前更新`;
  const d = new Date(ts);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')} 更新`;
}

interface TrainingTemplatesViewProps {
  servers: ServerInstance[];
  onUseTemplate: (template: TrainingTemplate) => void;
  onToast: (msg: string) => void;
}

export const TrainingTemplatesView: React.FC<TrainingTemplatesViewProps> = ({
  servers,
  onUseTemplate,
  onToast,
}) => {
  const [templates, setTemplates] = useState<TrainingTemplate[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [query, setQuery] = useState('');
  const [families, setFamilies] = useState<TrainingFamilyOption[]>(FALLBACK_FAMILIES);
  const [editorOpen, setEditorOpen] = useState(false);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [draft, setDraft] = useState<TemplateDraft>(() => defaultDraft(servers));
  const [editorMode, setEditorMode] = useState<TemplateEditorMode>('ui');
  const [editorText, setEditorText] = useState('');
  const [editorError, setEditorError] = useState('');
  const [editorMarkerIssue, setEditorMarkerIssue] = useState('');
  const [uiError, setUiError] = useState('');
  const [advancedError, setAdvancedError] = useState('');
  const [newOverrideKey, setNewOverrideKey] = useState('');
  const [newOverrideType, setNewOverrideType] = useState<OverrideValueType>('string');
  const [newOverrideValue, setNewOverrideValue] = useState('');
  const [saving, setSaving] = useState(false);
  const [deleting, setDeleting] = useState<TrainingTemplate | null>(null);
  const [deleteBusy, setDeleteBusy] = useState(false);
  const [duplicatingId, setDuplicatingId] = useState<string | null>(null);

  const trainServers = useMemo(
    () =>
      servers.filter(
        (s) =>
          s.kind === 'modal' ||
          s.kind === 'fizgig' ||
          (s.kind === 'colab' && Boolean(s.config && (s.config as Record<string, unknown>).fizgig_enabled))
      ),
    [servers]
  );

  const loadTemplates = useCallback(
    async (showSpinner = true) => {
      if (showSpinner) setLoading(true);
      setError('');
      try {
        const res = await apiClient.listTrainingTemplates();
        setTemplates(Array.isArray(res.templates) ? res.templates : []);
      } catch (err) {
        setError(err instanceof Error ? err.message : String(err));
      } finally {
        if (showSpinner) setLoading(false);
      }
    },
    []
  );

  useEffect(() => {
    void loadTemplates();
  }, [loadTemplates]);

  useEffect(() => {
    let alive = true;
    apiClient
      .getTrainingSchema()
      .then((res) => {
        if (alive && Array.isArray(res.families) && res.families.length > 0) {
          setFamilies(res.families);
        }
      })
      .catch(() => {
        // Keep fallback family metadata when the schema endpoint is offline.
      });
    return () => {
      alive = false;
    };
  }, []);

  useEffect(() => {
    if (!editorOpen && !deleting) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape' || e.isComposing || e.keyCode === 229) return;
      if (saving || deleteBusy) return;
      e.preventDefault();
      if (deleting) setDeleting(null);
      else setEditorOpen(false);
    };
    window.addEventListener('keydown', onKey, true);
    return () => window.removeEventListener('keydown', onKey, true);
  }, [editorOpen, deleting, saving, deleteBusy]);

  const familyMap = useMemo(() => {
    const map = new Map<string, TrainingFamilyOption>();
    for (const fam of families) map.set(fam.key, fam);
    return map;
  }, [families]);

  const serverMap = useMemo(() => {
    const map = new Map<string, ServerInstance>();
    for (const srv of servers) map.set(srv.id, srv);
    return map;
  }, [servers]);

  const activeFamily = useMemo(
    () => familyMap.get(draft.family) || null,
    [familyMap, draft.family]
  );
  const familyPresets = activeFamily?.presets || [];
  const familyAdvancedFields = activeFamily?.advancedFields || [];
  const megapixelChoices = activeFamily?.megapixelChoices?.length
    ? activeFamily.megapixelChoices
    : MP_CHOICES;
  const schemaFieldMap = useMemo(() => {
    const map = new Map<string, TrainingAdvancedField>();
    for (const field of familyAdvancedFields) map.set(field.key, field);
    return map;
  }, [familyAdvancedFields]);
  const precisionChoices = useMemo(() => {
    const row = schemaFieldMap.get('FAMILY_PRECISION');
    return row && row.choices.length > 0 ? row.choices : DEFAULT_PRECISION_CHOICES;
  }, [schemaFieldMap]);
  const dynamicAdvancedGroups = useMemo(() => {
    const buckets: Record<AdvancedGroupKey, TrainingAdvancedField[]> = {
      optimizer: [],
      memory: [],
      save: [],
      sample: [],
    };
    for (const field of familyAdvancedFields) {
      if (CORE_OVERRIDE_KEYS.has(field.key)) continue;
      if (field.group === 'lora' || field.group === 'memory') buckets.memory.push(field);
      else if (field.group === 'save') buckets.save.push(field);
      else if (field.group === 'sample') buckets.sample.push(field);
      else buckets.optimizer.push(field);
    }
    return buckets;
  }, [familyAdvancedFields]);
  const knownAdvancedKeys = useMemo(() => {
    const keys = new Set<string>(CORE_OVERRIDE_KEYS);
    for (const field of familyAdvancedFields) keys.add(field.key);
    return keys;
  }, [familyAdvancedFields]);
  const customOverrideKeys = useMemo(
    () => Object.keys(draft.overrides).filter((key) => !knownAdvancedKeys.has(key)),
    [draft.overrides, knownAdvancedKeys]
  );
  const overrideCount = useMemo(
    () =>
      Object.values(draft.overrides).filter((value) => String(value ?? '').trim() !== '').length,
    [draft.overrides]
  );

  const orderedFamilies = useMemo(() => {
    const list = [...families];
    if (draft.family && !list.some((f) => f.key === draft.family)) {
      list.push({
        key: draft.family,
        displayName: draft.family,
        supportsEdit: false,
        defaultMode: 't2i',
        megapixelChoices: MP_CHOICES,
      });
    }
    return list;
  }, [families, draft.family]);

  const visibleTemplates = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return templates;
    return templates.filter((t) => {
      const famName = familyMap.get(t.family)?.displayName || t.family;
      return [t.name, t.description, t.family, famName, t.preset, t.loraBase]
        .filter(Boolean)
        .some((text) => String(text).toLowerCase().includes(q));
    });
  }, [templates, query, familyMap]);

  const resetEditorTransient = () => {
    setEditorMode('ui');
    setEditorText('');
    setEditorError('');
    setEditorMarkerIssue('');
    setUiError('');
    setAdvancedError('');
    setNewOverrideKey('');
    setNewOverrideType('string');
    setNewOverrideValue('');
  };

  const openCreate = () => {
    setEditingId(null);
    setDraft(defaultDraft(servers));
    resetEditorTransient();
    setEditorOpen(true);
  };

  const openEdit = (template: TrainingTemplate) => {
    setEditingId(template.id);
    setDraft(draftFromTemplate(template));
    resetEditorTransient();
    setEditorOpen(true);
  };

  const patchDraft = <K extends keyof TemplateDraft>(key: K, value: TemplateDraft[K]) => {
    setDraft((prev) => ({ ...prev, [key]: value }));
    setUiError('');
  };

  const setOverrideValue = (key: string, value: string, type?: OverrideValueType) => {
    setDraft((prev) => {
      const nextValues = { ...prev.overrides };
      const nextTypes = { ...prev.overrideTypes };
      const text = String(value ?? '');
      if (!text.trim()) {
        delete nextValues[key];
        delete nextTypes[key];
      } else {
        nextValues[key] = text;
        if (type) nextTypes[key] = type;
        else if (!nextTypes[key]) nextTypes[key] = 'string';
      }
      return { ...prev, overrides: nextValues, overrideTypes: nextTypes };
    });
    setAdvancedError('');
    setUiError('');
  };

  const setOverrideType = (key: string, type: OverrideValueType) => {
    setDraft((prev) => {
      const nextValues = { ...prev.overrides };
      const current = String(nextValues[key] ?? '');
      if (type === 'boolean' && current !== 'true' && current !== 'false') {
        nextValues[key] = 'true';
      }
      return {
        ...prev,
        overrides: nextValues,
        overrideTypes: { ...prev.overrideTypes, [key]: type },
      };
    });
    setAdvancedError('');
  };

  const removeOverride = (key: string) => {
    setDraft((prev) => {
      const nextValues = { ...prev.overrides };
      const nextTypes = { ...prev.overrideTypes };
      delete nextValues[key];
      delete nextTypes[key];
      return { ...prev, overrides: nextValues, overrideTypes: nextTypes };
    });
    setAdvancedError('');
    setUiError('');
  };

  const handleAddCustomOverride = () => {
    const key = newOverrideKey.trim();
    if (!OVERRIDE_KEY_RE.test(key)) {
      setAdvancedError('参数名需以字母开头，仅含字母、数字、下划线，最多 64 个字符');
      return;
    }
    if (knownAdvancedKeys.has(key) || Object.prototype.hasOwnProperty.call(draft.overrides, key)) {
      setAdvancedError(`参数 ${key} 已在高级参数列表中，可直接修改对应控件`);
      return;
    }
    const value = newOverrideValue.trim();
    if (newOverrideType === 'boolean') {
      if (value !== 'true' && value !== 'false') {
        setAdvancedError('布尔参数值需为 true 或 false');
        return;
      }
    } else if (newOverrideType === 'number') {
      if (!value || !Number.isFinite(Number(value))) {
        setAdvancedError('数字参数值需为有效数字');
        return;
      }
    } else if (!value) {
      setAdvancedError('请填写参数值');
      return;
    }
    setDraft((prev) => ({
      ...prev,
      overrides: { ...prev.overrides, [key]: value },
      overrideTypes: { ...prev.overrideTypes, [key]: newOverrideType },
    }));
    setNewOverrideKey('');
    setNewOverrideValue('');
    setAdvancedError('');
    setUiError('');
  };

  const switchEditorMode = (next: TemplateEditorMode) => {
    if (saving || next === editorMode) return;
    if (next === 'editor') {
      const payload = draftToTemplatePayload(draft, false);
      setEditorText(JSON.stringify(payload, null, 2));
      setEditorError('');
      setEditorMarkerIssue('');
      setUiError('');
      setEditorMode('editor');
      return;
    }
    try {
      const payload = parseTemplateEditorText(editorText);
      setDraft(draftFromPayload(payload));
      setEditorError('');
      setUiError('');
      setEditorMode('ui');
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      setEditorError(msg);
      onToast(msg);
    }
  };

  const handleSave = async () => {
    if (saving) return;
    let payload: TrainingTemplateInput;
    try {
      payload =
        editorMode === 'editor'
          ? parseTemplateEditorText(editorText)
          : draftToTemplatePayload(draft, true);
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      if (editorMode === 'editor') setEditorError(msg);
      else setUiError(msg);
      onToast(msg);
      return;
    }
    setSaving(true);
    try {
      if (editingId) {
        const saved = await apiClient.updateTrainingTemplate(editingId, payload);
        setTemplates((prev) =>
          [saved, ...prev.filter((item) => item.id !== saved.id)].sort(
            (a, b) => b.updatedAt - a.updatedAt
          )
        );
        onToast(`已更新训练模板「${saved.name}」`);
      } else {
        const created = await apiClient.createTrainingTemplate(payload);
        setTemplates((prev) =>
          [created, ...prev].sort((a, b) => b.updatedAt - a.updatedAt)
        );
        onToast(`已新建训练模板「${created.name}」`);
      }
      setEditorOpen(false);
      setEditingId(null);
    } catch (err) {
      onToast(`保存训练模板失败：${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setSaving(false);
    }
  };

  const handleDuplicate = async (template: TrainingTemplate) => {
    if (duplicatingId) return;
    setDuplicatingId(template.id);
    try {
      const copy: TrainingTemplateInput = {
        name: `${template.name} 副本`,
        description: template.description,
        family: template.family,
        trainMode: template.trainMode,
        rank: template.rank,
        epochs: template.epochs,
        megapixels: template.megapixels,
        serverId: template.serverId,
        loraBase: template.loraBase,
        loraVersion: template.loraVersion,
        preset: template.preset,
        overrides: template.overrides,
        sampleAtFirst: template.sampleAtFirst,
        shutdownAfterTrain: template.shutdownAfterTrain,
        sampleMaxOutputs: template.sampleMaxOutputs,
        sampleEveryNEpochs: template.sampleEveryNEpochs,
      };
      const created = await apiClient.createTrainingTemplate(copy);
      setTemplates((prev) =>
        [created, ...prev].sort((a, b) => b.updatedAt - a.updatedAt)
      );
      onToast(`已复制训练模板「${created.name}」`);
    } catch (err) {
      onToast(`复制训练模板失败：${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setDuplicatingId(null);
    }
  };

  const handleDelete = async () => {
    if (!deleting || deleteBusy) return;
    setDeleteBusy(true);
    try {
      await apiClient.deleteTrainingTemplate(deleting.id);
      setTemplates((prev) => prev.filter((item) => item.id !== deleting.id));
      onToast(`已删除训练模板「${deleting.name}」`);
      setDeleting(null);
    } catch (err) {
      onToast(`删除训练模板失败：${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setDeleteBusy(false);
    }
  };

  const renderCardChips = (template: TrainingTemplate) => {
    const chips: string[] = [
      MODE_LABELS[template.trainMode] || template.trainMode,
      `r${template.rank}`,
      `${template.epochs} epochs`,
      `${template.megapixels} MP`,
    ];
    if (template.preset) chips.push(`预设 ${template.preset}`);
    const overrideCount = Object.keys(template.overrides || {}).length;
    if (overrideCount > 0) chips.push(`${overrideCount} 项高级参数`);
    if (template.sampleAtFirst) chips.push('首轮采样');
    if (template.shutdownAfterTrain) chips.push('训后关机');
    if (template.sampleEveryNEpochs > 0) chips.push(`每 ${template.sampleEveryNEpochs}e 采样`);
    return chips;
  };

  const renderOverrideControl = (
    key: string,
    opts: {
      type: OverrideValueType;
      choices?: string[];
      defaultLabel?: string;
      placeholder?: string;
    }
  ) => {
    const value = draft.overrides[key] ?? '';
    const type = draft.overrideTypes[key] || opts.type;
    const defaultOptionLabel = `默认${opts.defaultLabel ? `：${opts.defaultLabel}` : '（远端）'}`;
    if (type === 'boolean') {
      return (
        <FilterSelect
          className="form-field compact"
          ariaLabel={`高级参数 ${key}`}
          value={value}
          onChange={(val) => setOverrideValue(key, val, 'boolean')}
          options={[
            { value: '', label: defaultOptionLabel },
            { value: 'true', label: '开启' },
            { value: 'false', label: '关闭' },
          ]}
        />
      );
    }
    const choices = opts.choices || [];
    if (choices.length > 0) {
      const options = [
        { value: '', label: defaultOptionLabel },
        ...choices.map((choice) => ({ value: choice, label: choice })),
      ];
      if (value && !choices.includes(value)) {
        options.push({ value, label: `${value}（自定义）` });
      }
      return (
        <FilterSelect
          className="form-field compact"
          ariaLabel={`高级参数 ${key}`}
          value={value}
          onChange={(val) => setOverrideValue(key, val, type)}
          options={options}
        />
      );
    }
    return (
      <input
        className="server-config-input template-adv-input"
        aria-label={`高级参数 ${key}`}
        inputMode={opts.type === 'number' ? 'decimal' : undefined}
        value={value}
        placeholder={opts.placeholder || defaultOptionLabel}
        onChange={(e) => setOverrideValue(key, e.target.value, type)}
      />
    );
  };

  const renderAdvancedField = (
    key: string,
    label: string,
    opts: {
      type: OverrideValueType;
      choices?: string[];
      defaultLabel?: string;
      placeholder?: string;
    }
  ) => (
    <label key={key} className="template-adv-field">
      <span title={`${label} (${key})`}>{label}</span>
      {renderOverrideControl(key, opts)}
    </label>
  );

  const renderCoreField = (field: CoreOverrideField) => {
    const schemaField = schemaFieldMap.get(field.key);
    const choices =
      field.key === 'FAMILY_PRECISION'
        ? precisionChoices
        : schemaField && schemaField.choices.length > 0
          ? schemaField.choices
          : undefined;
    const defaultLabel = schemaField ? formatDefaultValue(schemaField.default) : undefined;
    return renderAdvancedField(field.key, field.label, {
      type: field.type,
      choices,
      defaultLabel,
      placeholder: field.placeholder || (defaultLabel ? `默认：${defaultLabel}` : undefined),
    });
  };

  const renderSchemaField = (field: TrainingAdvancedField) => {
    const type = inferSchemaFieldType(field);
    const defaultLabel = formatDefaultValue(field.default);
    return renderAdvancedField(field.key, field.label, {
      type,
      choices: field.choices,
      defaultLabel,
      placeholder: `默认：${defaultLabel}`,
    });
  };

  const renderCustomOverrideRow = (key: string) => {
    const type = draft.overrideTypes[key] || 'string';
    return (
      <div key={key} className="template-adv-custom-row">
        {renderAdvancedField(key, key, { type })}
        <label className="template-adv-field template-adv-type-field">
          <span>类型</span>
          <FilterSelect
            className="form-field compact"
            ariaLabel={`${key} 类型`}
            value={type}
            onChange={(val) => setOverrideType(key, val as OverrideValueType)}
            options={[
              { value: 'string', label: '文本' },
              { value: 'number', label: '数字' },
              { value: 'boolean', label: '开关' },
            ]}
          />
        </label>
        <button
          type="button"
          className="mini-icon-btn template-adv-remove"
          title={`移除高级参数 ${key}`}
          aria-label={`移除高级参数 ${key}`}
          onClick={() => removeOverride(key)}
        >
          <MaterialIcon name="close" size={14} />
        </button>
      </div>
    );
  };

  const advancedGroups: Array<{
    key: AdvancedGroupKey;
    core: CoreOverrideField[];
    schema: TrainingAdvancedField[];
  }> = (['optimizer', 'memory', 'save', 'sample'] as AdvancedGroupKey[]).map(
    (groupKey) => ({
      key: groupKey,
      core: CORE_OVERRIDE_FIELDS.filter((field) => field.group === groupKey),
      schema: dynamicAdvancedGroups[groupKey],
    })
  );

  return (
    <div className="workspace-scroll training-templates-page" style={{ paddingBottom: 100 }}>
      <div className="templates-page-head">
        <div>
          <h2 className="templates-page-title">训练模板</h2>
          <div className="templates-page-subtitle">
            保存常用训练参数组合，一键带入推送训练；模板全局共享，可复用同一套配方训练不同数据集
          </div>
        </div>
        <div className="templates-page-actions">
          <button
            type="button"
            className="server-config-btn"
            onClick={() => void loadTemplates()}
            disabled={loading}
            title="刷新训练模板列表"
          >
            <MaterialIcon name="refresh" size={15} />
            <span>{loading ? '加载中…' : '刷新'}</span>
          </button>
          <button type="button" className="editor-primary-pill" onClick={openCreate}>
            <MaterialIcon name="add" size={16} />
            <span>新建模板</span>
          </button>
        </div>
      </div>

      <div className="templates-toolbar">
        <div className="home-search templates-search">
          <MaterialIcon name="search" size={17} style={{ color: 'rgba(255,255,255,0.55)' }} />
          <input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="搜索模板名称、基座、预设或高级参数…"
            aria-label="搜索训练模板"
          />
          {query && (
            <button
              type="button"
              className="mini-icon-btn"
              onClick={() => setQuery('')}
              aria-label="清除搜索"
            >
              <MaterialIcon name="close" size={14} />
            </button>
          )}
        </div>
        <span className="templates-count-badge">
          共 {templates.length} 个模板{query.trim() ? ` · 匹配 ${visibleTemplates.length} 个` : ''}
        </span>
      </div>

      {error && (
        <div className="templates-error" role="alert">
          <MaterialIcon name="error_outline" size={18} />
          <span>读取训练模板失败：{error}</span>
          <button
            type="button"
            className="server-config-btn"
            onClick={() => void loadTemplates()}
          >
            重试
          </button>
        </div>
      )}

      {loading && templates.length === 0 ? (
        <div className="templates-empty">
          <MaterialIcon name="sync" size={30} className="templates-spin" />
          <div className="templates-empty-title">正在读取训练模板…</div>
        </div>
      ) : visibleTemplates.length === 0 ? (
        <div className="templates-empty">
          <MaterialIcon name="view_agenda" size={38} style={{ color: 'rgba(255,255,255,0.3)' }} />
          <div className="templates-empty-title">
            {templates.length === 0 ? '还没有训练模板' : '没有匹配的训练模板'}
          </div>
          <div className="templates-empty-sub">
            {templates.length === 0
              ? '新建一个模板保存基座、rank、epochs、分辨率与高级参数；之后可一键带入推送训练。'
              : '换个关键词，或清除搜索查看全部模板。'}
          </div>
          {templates.length === 0 ? (
            <button type="button" className="editor-primary-pill" onClick={openCreate}>
              <MaterialIcon name="add" size={16} />
              <span>新建第一个模板</span>
            </button>
          ) : (
            <button
              type="button"
              className="server-config-btn"
              onClick={() => setQuery('')}
            >
              清除搜索
            </button>
          )}
        </div>
      ) : (
        <div className="template-grid" role="list" aria-label="训练模板列表">
          {visibleTemplates.map((template) => {
            const familyName = familyMap.get(template.family)?.displayName || template.family;
            const serverName = template.serverId
              ? serverMap.get(template.serverId)?.name || template.serverId
              : '自动选择可用节点';
            const loraLabel = template.loraBase
              ? `${template.loraBase}_${template.loraVersion || 'v1'}`
              : '名称随数据集';
            return (
              <article key={template.id} className="template-card" role="listitem">
                <div className="template-card-head">
                  <div className="template-card-title-wrap">
                    <div className="template-card-name">{template.name}</div>
                    <div className="template-card-family">
                      {familyName}
                      <span className="template-card-dot">·</span>
                      {serverName}
                    </div>
                  </div>
                  <span className="template-mode-badge">
                    {MODE_LABELS[template.trainMode] || template.trainMode}
                  </span>
                </div>

                {template.description && (
                  <p className="template-card-desc">{template.description}</p>
                )}

                <div className="template-chip-row">
                  {renderCardChips(template).map((chip) => (
                    <span key={chip} className="template-chip">
                      {chip}
                    </span>
                  ))}
                </div>

                <div className="template-card-detail">
                  <span>LoRA：{loraLabel}</span>
                  <span>
                    采样上限 {template.sampleMaxOutputs} 张
                    {template.sampleEveryNEpochs > 0
                      ? ` · 每 ${template.sampleEveryNEpochs} epoch`
                      : ''}
                  </span>
                </div>

                <div className="template-card-foot">
                  <span className="template-updated">{formatUpdatedAt(template.updatedAt)}</span>
                  <div className="template-card-actions">
                    <button
                      type="button"
                      className="mini-icon-btn"
                      title="编辑模板"
                      aria-label={`编辑模板 ${template.name}`}
                      onClick={() => openEdit(template)}
                    >
                      <MaterialIcon name="edit" size={17} />
                    </button>
                    <button
                      type="button"
                      className="mini-icon-btn"
                      title="复制模板"
                      aria-label={`复制模板 ${template.name}`}
                      disabled={duplicatingId === template.id}
                      onClick={() => void handleDuplicate(template)}
                    >
                      <MaterialIcon name="content_copy" size={16} />
                    </button>
                    <button
                      type="button"
                      className="mini-icon-btn template-delete-icon"
                      title="删除模板"
                      aria-label={`删除模板 ${template.name}`}
                      onClick={() => setDeleting(template)}
                    >
                      <MaterialIcon name="delete" size={17} />
                    </button>
                  </div>
                </div>

                <button
                  type="button"
                  className="editor-primary-pill template-use-btn"
                  onClick={() => onUseTemplate(template)}
                >
                  <MaterialIcon name="rocket_launch" size={16} />
                  <span>用此模板推送训练</span>
                </button>
              </article>
            );
          })}
        </div>
      )}

      {editorOpen && (
        <div
          className="flow-modal-backdrop"
          onClick={() => {
            if (!saving) setEditorOpen(false);
          }}
        >
          <div
            className="flow-modal-card template-editor-modal"
            role="dialog"
            aria-modal="true"
            aria-label={editingId ? '编辑训练模板' : '新建训练模板'}
            onClick={(e) => e.stopPropagation()}
          >
            <div className="template-editor-head">
              <div style={{ display: 'flex', alignItems: 'center', gap: 8, minWidth: 0 }}>
                <MaterialIcon
                  name={editingId ? 'edit' : 'add'}
                  size={20}
                  style={{ color: '#a8c7fa' }}
                />
                <span style={{ fontFamily: 'var(--font-display)', fontSize: 17, fontWeight: 500 }}>
                  {editingId ? '编辑训练模板' : '新建训练模板'}
                </span>
              </div>
              <div className="template-editor-head-tools">
                <div
                  className="segmented-group template-mode-switch"
                  role="tablist"
                  aria-label="模板编辑模式"
                >
                  <button
                    type="button"
                    role="tab"
                    aria-selected={editorMode === 'ui'}
                    className={`segmented-btn ${editorMode === 'ui' ? 'active' : ''}`}
                    disabled={saving}
                    onClick={() => switchEditorMode('ui')}
                    title="用表单控件编辑全部参数与高级参数"
                  >
                    <MaterialIcon name="tune" size={14} />
                    <span>UI</span>
                  </button>
                  <button
                    type="button"
                    role="tab"
                    aria-selected={editorMode === 'editor'}
                    className={`segmented-btn ${editorMode === 'editor' ? 'active' : ''}`}
                    disabled={saving}
                    onClick={() => switchEditorMode('editor')}
                    title="直接编辑完整模板 JSON"
                  >
                    <MaterialIcon name="terminal" size={14} />
                    <span>编辑器</span>
                  </button>
                </div>
                <button
                  type="button"
                  className="mini-icon-btn"
                  onClick={() => setEditorOpen(false)}
                  disabled={saving}
                  aria-label="关闭模板编辑器"
                >
                  <MaterialIcon name="close" size={18} />
                </button>
              </div>
            </div>

            <div className="template-editor-body">
              {editorMode === 'editor' ? (
                <div className="template-editor-code-wrap">
                  <div className="template-editor-code-bar">
                    <span>template.json</span>
                    {editorMarkerIssue ? (
                      <span className="template-editor-code-error" role="status">
                        JSON 语法错误：{editorMarkerIssue}
                      </span>
                    ) : (
                      <span>完整模板配置 · Monaco 编辑器</span>
                    )}
                  </div>
                  <MonacoJsonEditor
                    value={editorText}
                    ariaLabel="训练模板 JSON 编辑器"
                    onChange={(next) => {
                      setEditorText(next);
                      setEditorError('');
                    }}
                    onMarkerIssueChange={(issue) =>
                      setEditorMarkerIssue(issue ?? '')
                    }
                  />
                  {editorError && (
                    <div className="save-template-error" role="alert">
                      <MaterialIcon name="error_outline" size={15} />
                      <span>{editorError}</span>
                    </div>
                  )}
                  <div className="template-hint">
                    切换到「UI」会解析并校验以上 JSON，所有字段（含高级参数 overrides）会同步回表单控件；支持语法高亮、实时校验、查找、括号匹配与格式化（Shift+Alt+F）。
                  </div>
                </div>
              ) : (
                <>
                  {uiError && (
                    <div className="save-template-error" role="alert">
                      <MaterialIcon name="error_outline" size={15} />
                      <span>{uiError}</span>
                    </div>
                  )}
                  <div className="template-form-grid two">
                <label className="template-field">
                  <span>模板名称</span>
                  <input
                    className="server-config-input"
                    value={draft.name}
                    maxLength={80}
                    placeholder="例如：Krea2 人物风格 · r16 · 20e"
                    onChange={(e) => patchDraft('name', e.target.value)}
                    autoFocus
                  />
                </label>
                <label className="template-field">
                  <span>说明（可选）</span>
                  <input
                    className="server-config-input"
                    value={draft.description}
                    maxLength={300}
                    placeholder="这套配方的适用场景或注意事项"
                    onChange={(e) => patchDraft('description', e.target.value)}
                  />
                </label>
              </div>

              <div className="template-form-grid three">
                <label className="template-field">
                  <span>基座模型系列</span>
                  <FilterSelect
                    className="form-field compact"
                    ariaLabel="选择基座模型系列"
                    value={draft.family}
                    onChange={(val) => {
                      setDraft((prev) => ({
                        ...prev,
                        family: val,
                        megapixels: (() => {
                          const nextChoices = familyMap.get(val)?.megapixelChoices;
                          return nextChoices && nextChoices.length > 0 && !nextChoices.includes(prev.megapixels)
                            ? nextChoices.includes('1.0')
                              ? '1.0'
                              : nextChoices[0]
                            : prev.megapixels;
                        })(),
                        preset: '',
                      }));
                    }}
                    options={orderedFamilies.map((f) => ({
                      value: f.key,
                      label: f.displayName,
                    }))}
                  />
                </label>
                <div className="template-field">
                  <span>训练模式</span>
                  <div className="segmented-group" style={{ gridTemplateColumns: 'repeat(3, 1fr)' }}>
                    {(['auto', 't2i', 'i2i'] as const).map((mode) => (
                      <button
                        key={mode}
                        type="button"
                        className={`segmented-btn ${draft.trainMode === mode ? 'active' : ''}`}
                        onClick={() => patchDraft('trainMode', mode)}
                      >
                        {MODE_LABELS[mode]}
                      </button>
                    ))}
                  </div>
                </div>
                <label className="template-field">
                  <span>训练服务器 / 节点</span>
                  <FilterSelect
                    className="form-field compact"
                    ariaLabel="选择训练服务器"
                    value={draft.serverId}
                    onChange={(val) => patchDraft('serverId', val)}
                    options={[
                      { value: '', label: '自动选择可用节点' },
                      ...trainServers.map((s) => ({
                        value: s.id,
                        label: `${s.name}${s.status === 'online' ? '' : ` (${s.status})`}`,
                      })),
                    ]}
                  />
                </label>
              </div>

              <div className="template-form-grid three">
                <label className="template-field">
                  <span>LoRA 基础名称（可选）</span>
                  <input
                    className="server-config-input"
                    value={draft.loraBase}
                    maxLength={80}
                    placeholder="留空则使用数据集名称"
                    onChange={(e) => patchDraft('loraBase', e.target.value)}
                  />
                </label>
                <label className="template-field">
                  <span>版本后缀</span>
                  <input
                    className="server-config-input"
                    value={draft.loraVersion}
                    maxLength={32}
                    placeholder="v1"
                    onChange={(e) => patchDraft('loraVersion', e.target.value)}
                  />
                </label>
                <div className="template-field">
                  <span>LoRA Rank</span>
                  <div className="segmented-group" style={{ gridTemplateColumns: 'repeat(4, 1fr)' }}>
                    {[8, 16, 32, 64].map((r) => (
                      <button
                        key={r}
                        type="button"
                        className={`segmented-btn ${draft.rank === r ? 'active' : ''}`}
                        onClick={() => patchDraft('rank', r)}
                      >
                        r{r}
                      </button>
                    ))}
                  </div>
                </div>
              </div>

              <div className="template-form-grid three">
                <label className="template-field">
                  <span>训练分辨率 (MP)</span>
                  <FilterSelect
                    className="form-field compact"
                    ariaLabel="选择训练分辨率"
                    value={draft.megapixels}
                    onChange={(val) => patchDraft('megapixels', val)}
                    options={megapixelChoices.map((mp) => ({
                      value: mp,
                      label: MP_LABELS[mp] || `${mp} MP`,
                    }))}
                  />
                </label>
                <label className="template-field">
                  <span>总 Epochs</span>
                  <input
                    type="number"
                    className="server-config-input"
                    min={1}
                    max={200}
                    step={1}
                    value={draft.epochs}
                    onChange={(e) =>
                      patchDraft('epochs', Math.max(1, Math.min(200, Number(e.target.value) || 1)))
                    }
                  />
                </label>
                <label className="template-field">
                  <span>自定义 Rank（1–128）</span>
                  <input
                    type="number"
                    className="server-config-input"
                    min={1}
                    max={128}
                    step={1}
                    value={draft.rank}
                    onChange={(e) =>
                      patchDraft('rank', Math.max(1, Math.min(128, Number(e.target.value) || 1)))
                    }
                  />
                </label>
              </div>

              {familyPresets.length > 0 ? (
                <label className="template-field">
                  <span>训练预设（可选）</span>
                  <FilterSelect
                    className="form-field compact"
                    ariaLabel="选择训练预设"
                    value={draft.preset}
                    onChange={(val) => patchDraft('preset', val)}
                    options={[
                      { value: '', label: '使用远端默认预设' },
                      ...familyPresets.map((p) => ({ value: p.name, label: p.name })),
                      ...(draft.preset && !familyPresets.some((p) => p.name === draft.preset)
                        ? [{ value: draft.preset, label: `${draft.preset}（当前自定义）` }]
                        : []),
                    ]}
                  />
                </label>
              ) : (
                <label className="template-field">
                  <span>训练预设 / Preset（可选）</span>
                  <input
                    className="server-config-input"
                    value={draft.preset}
                    placeholder="留空使用远端默认预设"
                    onChange={(e) => patchDraft('preset', e.target.value)}
                  />
                </label>
              )}

              <div className="template-editor-section-title">采样设置</div>
              <div className="template-form-grid three">
                <label className="template-field">
                  <span>单轮采样上限（1–24）</span>
                  <input
                    type="number"
                    className="server-config-input"
                    min={1}
                    max={24}
                    step={1}
                    value={draft.sampleMaxOutputs}
                    onChange={(e) =>
                      patchDraft(
                        'sampleMaxOutputs',
                        Math.max(1, Math.min(24, Number(e.target.value) || 6))
                      )
                    }
                  />
                </label>
                <label className="template-field">
                  <span>每隔 N Epoch 采样（0=关闭）</span>
                  <input
                    type="number"
                    className="server-config-input"
                    min={0}
                    max={50}
                    step={1}
                    value={draft.sampleEveryNEpochs}
                    onChange={(e) =>
                      patchDraft(
                        'sampleEveryNEpochs',
                        Math.max(0, Math.min(50, Number(e.target.value) || 0))
                      )
                    }
                  />
                </label>
                <div className="template-check-column">
                  <label className="template-check-row">
                    <input
                      type="checkbox"
                      checked={draft.sampleAtFirst}
                      onChange={(e) => patchDraft('sampleAtFirst', e.target.checked)}
                    />
                    <span>首轮立即采样验证</span>
                  </label>
                  <label className="template-check-row">
                    <input
                      type="checkbox"
                      checked={draft.shutdownAfterTrain}
                      onChange={(e) => patchDraft('shutdownAfterTrain', e.target.checked)}
                    />
                    <span>训练完成后自动关机</span>
                  </label>
                </div>
              </div>

              <div className="template-editor-section-title template-adv-title">
                <span>高级参数（Overrides）</span>
                <span className="template-adv-count">已设置 {overrideCount} 项</span>
              </div>
              <div className="template-hint">
                留空使用远端系列默认值；以下控件直接写入模板 overrides。需要批量粘贴时可切换到「编辑器」编辑完整 JSON。
              </div>

              {advancedGroups.map((group) => (
                <div key={group.key} className="template-adv-group">
                  <div className="template-adv-group-title">{ADVANCED_GROUP_LABELS[group.key]}</div>
                  <div className="template-adv-grid">
                    {group.core.map(renderCoreField)}
                    {group.schema.map(renderSchemaField)}
                  </div>
                </div>
              ))}

              <div className="template-adv-group">
                <div className="template-adv-group-title">
                  <span>其他高级参数（自定义键）</span>
                  {customOverrideKeys.length > 0 && (
                    <span className="template-adv-subcount">{customOverrideKeys.length} 项</span>
                  )}
                </div>
                {customOverrideKeys.length > 0 ? (
                  <div className="template-adv-custom-list">
                    {customOverrideKeys.map(renderCustomOverrideRow)}
                  </div>
                ) : (
                  <div className="template-hint">当前没有额外自定义参数；可在下方添加任意参数键。</div>
                )}
                <div className="template-adv-add">
                  <label className="template-adv-field">
                    <span>参数名</span>
                    <input
                      className="server-config-input template-adv-input"
                      aria-label="新高级参数名"
                      value={newOverrideKey}
                      placeholder="如 SAMPLE_WIDTH"
                      onChange={(e) => {
                        setNewOverrideKey(e.target.value);
                        setAdvancedError('');
                      }}
                    />
                  </label>
                  <label className="template-adv-field template-adv-type-field">
                    <span>类型</span>
                    <FilterSelect
                      className="form-field compact"
                      ariaLabel="新高级参数类型"
                      value={newOverrideType}
                      onChange={(val) => {
                        const nextType = val as OverrideValueType;
                        setNewOverrideType(nextType);
                        if (
                          nextType === 'boolean' &&
                          newOverrideValue !== 'true' &&
                          newOverrideValue !== 'false'
                        ) {
                          setNewOverrideValue('true');
                        } else if (
                          nextType !== 'boolean' &&
                          (newOverrideValue === 'true' || newOverrideValue === 'false')
                        ) {
                          setNewOverrideValue('');
                        }
                        setAdvancedError('');
                      }}
                      options={[
                        { value: 'string', label: '文本' },
                        { value: 'number', label: '数字' },
                        { value: 'boolean', label: '开关' },
                      ]}
                    />
                  </label>
                  <label className="template-adv-field">
                    <span>值</span>
                    {newOverrideType === 'boolean' ? (
                      <FilterSelect
                        className="form-field compact"
                        ariaLabel="新高级参数值"
                        value={newOverrideValue || 'true'}
                        onChange={(val) => setNewOverrideValue(val)}
                        options={[
                          { value: 'true', label: '开启' },
                          { value: 'false', label: '关闭' },
                        ]}
                      />
                    ) : (
                      <input
                        className="server-config-input template-adv-input"
                        aria-label="新高级参数值"
                        inputMode={newOverrideType === 'number' ? 'decimal' : undefined}
                        value={newOverrideValue}
                        placeholder={newOverrideType === 'number' ? '如 1.0' : '参数值'}
                        onChange={(e) => {
                          setNewOverrideValue(e.target.value);
                          setAdvancedError('');
                        }}
                      />
                    )}
                  </label>
                  <button
                    type="button"
                    className="server-config-btn template-adv-add-btn"
                    onClick={handleAddCustomOverride}
                  >
                    <MaterialIcon name="add" size={14} />
                    <span>添加参数</span>
                  </button>
                </div>
                {advancedError && (
                  <div className="save-template-error" role="alert">
                    <MaterialIcon name="error_outline" size={15} />
                    <span>{advancedError}</span>
                  </div>
                )}
              </div>
                </>
              )}
            </div>

            <div className="template-editor-foot">
              <button
                type="button"
                className="server-config-btn"
                onClick={() => setEditorOpen(false)}
                disabled={saving}
              >
                取消
              </button>
              <button
                type="button"
                className="editor-primary-pill"
                onClick={() => void handleSave()}
                disabled={saving}
              >
                <MaterialIcon name="save" size={16} />
                <span>{saving ? '保存中…' : editingId ? '保存修改' : '创建模板'}</span>
              </button>
            </div>
          </div>
        </div>
      )}

      {deleting && (
        <div
          className="flow-modal-backdrop flow-modal-backdrop--stacked"
          onClick={() => {
            if (!deleteBusy) setDeleting(null);
          }}
        >
          <div
            className="flow-modal-card template-confirm-modal"
            role="alertdialog"
            aria-modal="true"
            aria-label="删除训练模板"
            onClick={(e) => e.stopPropagation()}
          >
            <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
              <MaterialIcon name="delete" size={20} style={{ color: '#f28b82' }} />
              <span style={{ fontFamily: 'var(--font-display)', fontSize: 16, fontWeight: 500 }}>
                删除训练模板
              </span>
            </div>
            <p style={{ margin: 0, fontSize: 13, lineHeight: 1.6, color: 'rgba(255,255,255,0.72)' }}>
              确认删除模板「{deleting.name}」？已推送的训练任务不受影响，但无法再通过此模板开新任务。
            </p>
            <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
              <button
                type="button"
                className="server-config-btn"
                onClick={() => setDeleting(null)}
                disabled={deleteBusy}
              >
                取消
              </button>
              <button
                type="button"
                className="template-danger-btn"
                onClick={() => void handleDelete()}
                disabled={deleteBusy}
              >
                <MaterialIcon name="delete" size={15} />
                <span>{deleteBusy ? '删除中…' : '确认删除'}</span>
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
