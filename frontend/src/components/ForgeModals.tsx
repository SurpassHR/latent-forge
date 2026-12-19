import React, { useEffect, useMemo, useRef, useState } from 'react';
import { apiClient } from '../services/apiClient';
import {
  DATASET_TYPE_OPTIONS,
  getDatasetTypeMeta,
  type CaptionMode,
  type ColabServerConfig,
  type CollectionItem,
  type DatasetScheme,
  type DatasetType,
  type MediaAsset,
  type ResolvedI2IPair,
  type ServerInstance,
  type TrainingEnqueueInput,
  type TrainingFamilyOption,
} from '../types/flow';
import { MaterialIcon } from './MaterialIcon';

/* =========================================================
   1. Dataset Config & Export Modal
   ========================================================= */
interface DatasetConfigModalProps {
  open: boolean;
  collection: CollectionItem | null;
  itemCount: number;
  upscaledCount: number;
  captionedCount: number;
  onClose: () => void;
  onSave: (
    collectionId: string,
    patch: {
      name: string;
      datasetType: DatasetType;
      triggerWord: string;
      scheme: DatasetScheme;
      captionMode: CaptionMode;
    }
  ) => void;
  onExportZip: (collectionId: string, prependTrigger: boolean) => void;
  onOpenPairing?: (collectionId: string) => void;
  onOpenPushTrain?: (col: CollectionItem) => void;
}

export const DatasetConfigModal: React.FC<DatasetConfigModalProps> = ({
  open,
  collection,
  itemCount,
  upscaledCount,
  captionedCount,
  onClose,
  onSave,
  onExportZip,
  onOpenPairing,
  onOpenPushTrain,
}) => {
  const [name, setName] = useState('');
  const [datasetType, setDatasetType] = useState<DatasetType>('normal');
  const [triggerWord, setTriggerWord] = useState('');
  const [scheme, setScheme] = useState<DatasetScheme>('style');
  const [captionMode, setCaptionMode] = useState<CaptionMode>('long');
  const [prependTrigger, setPrependTrigger] = useState(true);

  useEffect(() => {
    if (!collection) return;
    setName(collection.name);
    setDatasetType(collection.datasetType || 'normal');
    setTriggerWord(collection.triggerWord || '');
    setScheme(collection.scheme || 'style');
    setCaptionMode(collection.captionMode || 'long');
  }, [collection, open]);

  useEffect(() => {
    if (!open || !collection) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape' || e.isComposing || e.keyCode === 229) return;
      e.preventDefault();
      e.stopImmediatePropagation();
      onClose();
    };
    window.addEventListener('keydown', onKey, true);
    return () => window.removeEventListener('keydown', onKey, true);
  }, [open, collection, onClose]);

  if (!open || !collection) return null;

  const selectedMeta = getDatasetTypeMeta(datasetType);

  return (
    <div className="flow-modal-backdrop" onClick={onClose}>
      <div
        className="flow-modal-card"
        style={{ width: 560, padding: 22, gap: 16 }}
        onClick={(e) => e.stopPropagation()}
      >
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <MaterialIcon name="tune" size={20} style={{ color: '#a8c7fa' }} />
            <span style={{ fontFamily: 'var(--font-display)', fontSize: 17, fontWeight: 500 }}>
              数据集配置 · {collection.name}
            </span>
          </div>
          <button type="button" className="mini-icon-btn" onClick={onClose}>
            <MaterialIcon name="close" size={18} />
          </button>
        </div>

        {/* Readiness Chips */}
        <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
          <span className="forge-micro-badge">素材数：{itemCount}</span>
          <span className="forge-micro-badge hr">
            已放大 HR：{upscaledCount}/{itemCount}
          </span>
          <span className="forge-micro-badge captioned">
            已打标：{captionedCount}/{itemCount}
          </span>
        </div>

        <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 12 }}>
          <div>
            <div style={{ fontSize: 12, color: 'rgba(255,255,255,0.6)', marginBottom: 6 }}>
              数据集名称
            </div>
            <input
              value={name}
              onChange={(e) => setName(e.target.value)}
              style={{
                width: '100%',
                height: 38,
                padding: '0 12px',
                borderRadius: 12,
                border: '1px solid rgba(255,255,255,0.16)',
                background: '#131314',
                color: '#fff',
                fontSize: 13,
              }}
            />
          </div>
          <div>
            <div style={{ fontSize: 12, color: 'rgba(255,255,255,0.6)', marginBottom: 6 }}>
              触发词 (Trigger Word)
            </div>
            <input
              value={triggerWord}
              onChange={(e) => setTriggerWord(e.target.value)}
              placeholder="例如：rm_style"
              style={{
                width: '100%',
                height: 38,
                padding: '0 12px',
                borderRadius: 12,
                border: '1px solid rgba(255,255,255,0.16)',
                background: '#131314',
                color: '#fff',
                fontSize: 13,
              }}
            />
          </div>
        </div>

        <div>
          <div style={{ fontSize: 12, color: 'rgba(255,255,255,0.6)', marginBottom: 6 }}>
            集合类型
          </div>
          <div className="segmented-group" style={{ gridTemplateColumns: 'repeat(5, 1fr)' }}>
            {DATASET_TYPE_OPTIONS.map((opt) => (
              <button
                key={opt.type}
                type="button"
                className={`segmented-btn ${datasetType === opt.type ? 'active' : ''}`}
                onClick={() => setDatasetType(opt.type)}
              >
                {opt.label}
              </button>
            ))}
          </div>
          <div style={{ fontSize: 11.5, color: 'rgba(255,255,255,0.52)', marginTop: 6 }}>
            {selectedMeta.description}
          </div>
        </div>

        <div>
          <div style={{ fontSize: 12, color: 'rgba(255,255,255,0.6)', marginBottom: 6 }}>
            打标格式
          </div>
          <div className="segmented-group" style={{ gridTemplateColumns: 'repeat(3, 1fr)' }}>
            {(
              [
                { id: 'long', label: '自然长句' },
                { id: 'short', label: '简短描述' },
                { id: 'tags', label: 'Tag 词条' },
              ] as const
            ).map((m) => (
              <button
                key={m.id}
                type="button"
                className={`segmented-btn ${captionMode === m.id ? 'active' : ''}`}
                onClick={() => setCaptionMode(m.id)}
              >
                {m.label}
              </button>
            ))}
          </div>
        </div>

        <div>
          <div style={{ fontSize: 12, color: 'rgba(255,255,255,0.6)', marginBottom: 6 }}>
            数据集方案 (Scheme)
          </div>
          <div className="segmented-group" style={{ gridTemplateColumns: 'repeat(4, 1fr)' }}>
            {(
              [
                { id: 'anime_character', label: '动漫角色' },
                { id: 'real_person', label: '真人写实' },
                { id: 'style', label: '画风风格' },
                { id: 'scenery', label: '场景环境' },
              ] as const
            ).map((sc) => (
              <button
                key={sc.id}
                type="button"
                className={`segmented-btn ${scheme === sc.id ? 'active' : ''}`}
                onClick={() => setScheme(sc.id)}
              >
                {sc.label}
              </button>
            ))}
          </div>
        </div>

        <div
          style={{
            padding: '10px 12px',
            borderRadius: 14,
            background: 'rgba(255,255,255,0.04)',
            border: '1px solid rgba(255,255,255,0.08)',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            gap: 10,
          }}
        >
          <label
            style={{
              display: 'inline-flex',
              alignItems: 'center',
              gap: 8,
              fontSize: 12.5,
              cursor: 'pointer',
            }}
          >
            <input
              type="checkbox"
              checked={prependTrigger}
              onChange={(e) => setPrependTrigger(e.target.checked)}
            />
            <span>导出时临时前置触发词（不改原图描述）</span>
          </label>
          <button
            type="button"
            style={{
              height: 30,
              padding: '0 12px',
              borderRadius: 999,
              background: 'rgba(255,255,255,0.1)',
              fontSize: 12,
              display: 'inline-flex',
              alignItems: 'center',
              gap: 5,
            }}
            onClick={() => onExportZip(collection.id, prependTrigger)}
          >
            <MaterialIcon name="archive" size={15} />
            <span>导出数据集 ZIP</span>
          </button>
        </div>

        <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
          <button type="button" style={{ padding: '0 14px', height: 34 }} onClick={onClose}>
            取消
          </button>
          {datasetType === 'i2i' && onOpenPairing && (
            <button
              type="button"
              className="pairing-btn"
              style={{ height: 34 }}
              onClick={() => {
                onSave(collection.id, {
                  name: name.trim() || collection.name,
                  datasetType,
                  triggerWord: triggerWord.trim(),
                  scheme,
                  captionMode,
                });
                onClose();
                onOpenPairing(collection.id);
              }}
            >
              <MaterialIcon name="compare" size={16} style={{ color: '#34d399' }} />
              <span>保存并进入配对台</span>
            </button>
          )}
          {onOpenPushTrain && !selectedMeta.isValidation && (
            <button
              type="button"
              className="pairing-btn"
              style={{ height: 34 }}
              onClick={() => {
                onSave(collection.id, {
                  name: name.trim() || collection.name,
                  datasetType,
                  triggerWord: triggerWord.trim(),
                  scheme,
                  captionMode,
                });
                onClose();
                onOpenPushTrain({
                  ...collection,
                  name: name.trim() || collection.name,
                  datasetType,
                  triggerWord: triggerWord.trim(),
                  scheme,
                  captionMode,
                });
              }}
            >
              <MaterialIcon name="rocket_launch" size={15} style={{ color: '#a8c7fa' }} />
              <span>保存并推送训练</span>
            </button>
          )}
          <button
            type="button"
            className="editor-primary-pill"
            onClick={() => {
              onSave(collection.id, {
                name: name.trim() || collection.name,
                datasetType,
                triggerWord: triggerWord.trim(),
                scheme,
                captionMode,
              });
              onClose();
            }}
          >
            保存配置
          </button>
        </div>
      </div>
    </div>
  );
};

/* =========================================================
   2. Push Training Modal (with Sample Reference Test Set)
   ========================================================= */
const DEFAULT_MP_CHOICES = ['0.25', '0.37', '0.5', '0.75', '1.0', '1.05', '1.5', '2.0', '2.4', '3.0', '4.2'];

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

const DEFAULT_FAMILIES: TrainingFamilyOption[] = [
  { key: 'moss_image', displayName: 'MOSS-Image', supportsEdit: true, defaultMode: 'i2i', megapixelChoices: DEFAULT_MP_CHOICES, defaultSampleAtFirst: true },
  { key: 'krea2', displayName: 'Krea 2', supportsEdit: false, defaultMode: 't2i', megapixelChoices: DEFAULT_MP_CHOICES, defaultSampleAtFirst: true },
  { key: 'qwen_image21', displayName: 'Qwen Image 2.1', supportsEdit: true, defaultMode: 't2i', megapixelChoices: DEFAULT_MP_CHOICES, defaultSampleAtFirst: true },
  { key: 'minimax_image', displayName: 'MiniMax H3 Image', supportsEdit: true, defaultMode: 't2i', megapixelChoices: DEFAULT_MP_CHOICES, defaultSampleAtFirst: true },
  { key: 'klein', displayName: 'Klein 9B', supportsEdit: true, defaultMode: 't2i', megapixelChoices: DEFAULT_MP_CHOICES, defaultSampleAtFirst: true },
  { key: 'flux3', displayName: 'Flux 3 Image Klein', supportsEdit: true, defaultMode: 't2i', megapixelChoices: DEFAULT_MP_CHOICES, defaultSampleAtFirst: true },
];

const PUSH_TRAIN_PREFS_KEY = 'lf_push_train_prefs_v1';

type OverrideDraftMap = Record<string, string>;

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

const CORE_OVERRIDE_KEYS = new Set([
  'LEARNING_RATE',
  'ADAPTIVE_LR',
  'MAX_GRAD_NORM',
  'SEED',
  'NETWORK_ALPHA',
  'BATCH_SIZE',
  'GRADIENT_ACCUMULATION',
  'FAMILY_PRECISION',
  'SAVE_EVERY_N_EPOCHS',
  'KEEP_LAST_N_STATES',
  'SAVE_STATE_ON_TRAIN_END',
  'SAMPLE_STEPS',
  'SAMPLE_CFG_SCALE',
  'SAMPLE_SEED',
]);

const DEFAULT_PRECISION_CHOICES = ['auto', 'bf16', 'int8', 'nf4', 'hqq'];

function buildTypedOverrides(draft: OverrideDraftMap): Record<string, string | number | boolean> {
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

interface PushTrainDatasetPrefs {
  loraName?: string;
  loraVersion?: string;
  valCollectionId?: string;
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

function loadPushTrainPrefs(): PushTrainPrefs {
  try {
    const raw = window.localStorage.getItem(PUSH_TRAIN_PREFS_KEY);
    if (!raw) return {};
    const parsed = JSON.parse(raw);
    return parsed && typeof parsed === 'object' ? (parsed as PushTrainPrefs) : {};
  } catch {
    return {};
  }
}

function savePushTrainPrefs(next: PushTrainPrefs): void {
  try {
    window.localStorage.setItem(PUSH_TRAIN_PREFS_KEY, JSON.stringify(next));
  } catch {
    // ignore storage quota / private mode errors
  }
}

interface PushTrainModalProps {
  open: boolean;
  collection: CollectionItem | null;
  lockDataset?: boolean;
  collections: CollectionItem[];
  allActiveAssets: MediaAsset[];
  getDescendantCollectionIds: (colId: string) => string[];
  getResolvedCollectionPairs: (colId: string) => ResolvedI2IPair[];
  servers: ServerInstance[];
  onOpenCollection?: (colId: string) => void;
  onCreateValidationCollection?: (
    name: string,
    datasetType: 't2i_val' | 'i2i_val'
  ) => Promise<CollectionItem | null>;
  onClose: () => void;
  onSubmit: (input: TrainingEnqueueInput) => void;
}

export const PushTrainModal: React.FC<PushTrainModalProps> = ({
  open,
  collection,
  lockDataset = false,
  collections,
  allActiveAssets,
  getDescendantCollectionIds,
  getResolvedCollectionPairs,
  servers,
  onOpenCollection,
  onCreateValidationCollection,
  onClose,
  onSubmit,
}) => {
  const trainServers = useMemo(
    () =>
      servers.filter(
        (s) =>
          s.kind === 'modal' ||
          s.kind === 'fizgig' ||
          (s.kind === 'colab' && Boolean((s.config as Partial<ColabServerConfig> | undefined)?.fizgig_enabled))
      ),
    [servers]
  );
  const activeCollections = useMemo(
    () => collections.filter((c) => !c.trashed),
    [collections]
  );
  const trainingCollections = useMemo(
    () => activeCollections.filter((c) => getDatasetTypeMeta(c.datasetType).isTrainable),
    [activeCollections]
  );

  const [selectedDatasetId, setSelectedDatasetId] = useState('');
  const [serverId, setServerId] = useState(trainServers[0]?.id || 'srv-modal-l40s');
  const [trainMode, setTrainMode] = useState<'auto' | 't2i' | 'i2i'>('auto');
  const [families, setFamilies] = useState<TrainingFamilyOption[]>(DEFAULT_FAMILIES);
  const [schemaOnline, setSchemaOnline] = useState(false);
  const [schemaSourceName, setSchemaSourceName] = useState('');
  const [family, setFamily] = useState('moss_image');
  const [loraName, setLoraName] = useState('');
  const [loraVersion, setLoraVersion] = useState('v1');
  const [rank, setRank] = useState(16);
  const [epochs, setEpochs] = useState(20);
  const [megapixels, setMegapixels] = useState('1.0');
  const [sampleAtFirst, setSampleAtFirst] = useState(true);
  const [shutdownAfterTrain, setShutdownAfterTrain] = useState(false);

  const [valCollectionId, setValCollectionId] = useState<string>('');
  const [creatingVal, setCreatingVal] = useState(false);
  const [sampleMaxOutputs, setSampleMaxOutputs] = useState(6);
  const [sampleEveryNEpochs, setSampleEveryNEpochs] = useState(2);
  const [fizgigPreset, setFizgigPreset] = useState<string>('');
  const [overridesDraft, setOverridesDraft] = useState<OverrideDraftMap>({});
  const [advancedOpen, setAdvancedOpen] = useState(false);
  const hydratedColRef = useRef<string | null>(null);
  const skipNextSaveRef = useRef(false);

  const activeCol = useMemo(
    () =>
      trainingCollections.find((c) => c.id === selectedDatasetId) ||
      (collection && getDatasetTypeMeta(collection.datasetType).isTrainable ? collection : null) ||
      trainingCollections[0] ||
      null,
    [trainingCollections, selectedDatasetId, collection]
  );

  const activePairs = useMemo(
    () => (activeCol?.datasetType === 'i2i' ? getResolvedCollectionPairs(activeCol.id) : []),
    [activeCol, getResolvedCollectionPairs]
  );

  const datasetAssets = useMemo(() => {
    if (!activeCol) return [];
    if (activePairs.length > 0) {
      return activePairs.map((p) => ({
        ...p.endAsset,
        caption: p.instruction || p.endAsset.caption,
        captionStatus: p.instruction.trim() ? 'done' : p.endAsset.captionStatus,
      }));
    }
    const ids = new Set(getDescendantCollectionIds(activeCol.id));
    return allActiveAssets.filter((a) => a.collectionId && ids.has(a.collectionId));
  }, [activeCol, activePairs, allActiveAssets, getDescendantCollectionIds]);

  const effectiveMode: 't2i' | 'i2i' =
    trainMode === 'auto'
      ? activeCol?.datasetType === 'i2i'
        ? 'i2i'
        : 't2i'
      : trainMode;
  const expectedValType: 't2i_val' | 'i2i_val' =
    effectiveMode === 'i2i' ? 'i2i_val' : 't2i_val';

  const matchingValCollections = useMemo(
    () => activeCollections.filter((c) => c.datasetType === expectedValType),
    [activeCollections, expectedValType]
  );

  const getValImages = (colId: string) => {
    const ids = new Set(getDescendantCollectionIds(colId));
    return allActiveAssets.filter(
      (a) => a.kind === 'image' && a.collectionId && ids.has(a.collectionId)
    );
  };

  const selectedValCol = useMemo(
    () => matchingValCollections.find((c) => c.id === valCollectionId) || null,
    [matchingValCollections, valCollectionId]
  );

  const selectedValImages = useMemo(
    () => (selectedValCol ? getValImages(selectedValCol.id) : []),
    [selectedValCol, allActiveAssets, getDescendantCollectionIds]
  );

  useEffect(() => {
    if (!open) {
      hydratedColRef.current = null;
      return;
    }
    const prefs = loadPushTrainPrefs();
    const initCol =
      (collection && getDatasetTypeMeta(collection.datasetType).isTrainable
        ? collection
        : null) ||
      trainingCollections[0] ||
      null;
    if (initCol) {
      setSelectedDatasetId(initCol.id);
    }
    const rememberedSrv =
      prefs.serverId && trainServers.some((s) => s.id === prefs.serverId)
        ? prefs.serverId
        : null;
    const defaultSrv =
      trainServers.find((s) => s.status === 'online') ||
      trainServers.find((s) => s.active) ||
      trainServers.find((s) => s.kind === 'modal') ||
      trainServers[0];
    if (rememberedSrv) {
      setServerId(rememberedSrv);
    } else if (defaultSrv) {
      setServerId(defaultSrv.id);
    }
    if (typeof prefs.rank === 'number' && Number.isFinite(prefs.rank)) {
      setRank(Math.max(1, Math.min(128, Math.round(prefs.rank))));
    }
    if (typeof prefs.epochs === 'number' && Number.isFinite(prefs.epochs)) {
      setEpochs(Math.max(1, Math.min(200, Math.round(prefs.epochs))));
    }
    if (typeof prefs.megapixels === 'string' && prefs.megapixels.trim()) {
      setMegapixels(prefs.megapixels.trim());
    }
    if (typeof prefs.sampleAtFirst === 'boolean') {
      setSampleAtFirst(prefs.sampleAtFirst);
    }
    if (typeof prefs.sampleMaxOutputs === 'number' && Number.isFinite(prefs.sampleMaxOutputs)) {
      setSampleMaxOutputs(Math.max(1, Math.min(24, Math.round(prefs.sampleMaxOutputs))));
    }
    if (typeof prefs.sampleEveryNEpochs === 'number' && Number.isFinite(prefs.sampleEveryNEpochs)) {
      setSampleEveryNEpochs(Math.max(0, Math.min(50, Math.round(prefs.sampleEveryNEpochs))));
    }
    if (typeof prefs.fizgigPreset === 'string') {
      setFizgigPreset(prefs.fizgigPreset);
    }
    if (prefs.overridesDraft && typeof prefs.overridesDraft === 'object') {
      setOverridesDraft(prefs.overridesDraft);
    }
    setShutdownAfterTrain(false);
  }, [open, collection?.id]);

  // Sync dataset-dependent defaults (preferring last remembered choices)
  useEffect(() => {
    if (!open || !activeCol) return;
    const prefs = loadPushTrainPrefs();
    const dsPrefs = prefs.byDataset?.[activeCol.id] || {};
    const isI2I = activeCol.datasetType === 'i2i';
    setTrainMode(dsPrefs.trainMode || (isI2I ? 'i2i' : 'auto'));
    setFamily(dsPrefs.family || (isI2I ? 'moss_image' : 'krea2'));
    const verMatch = activeCol.name.match(/^(.*?)[_-](v\d+)$/i);
    const defaultBase = verMatch && verMatch[1] ? verMatch[1] : activeCol.name;
    const defaultVer = verMatch && verMatch[2] ? verMatch[2].toLowerCase() : 'v1';
    setLoraName(typeof dsPrefs.loraName === 'string' && dsPrefs.loraName.trim() ? dsPrefs.loraName : defaultBase);
    setLoraVersion(typeof dsPrefs.loraVersion === 'string' && dsPrefs.loraVersion.trim() ? dsPrefs.loraVersion : defaultVer);
    if (
      dsPrefs.valCollectionId &&
      matchingValCollections.some((c) => c.id === dsPrefs.valCollectionId)
    ) {
      setValCollectionId(dsPrefs.valCollectionId);
    }
    if (typeof dsPrefs.fizgigPreset === 'string') {
      setFizgigPreset(dsPrefs.fizgigPreset);
    }
    hydratedColRef.current = activeCol.id;
    skipNextSaveRef.current = true;
  }, [open, activeCol?.id]);

  // Remember latest options across sessions
  useEffect(() => {
    if (!open || !activeCol || hydratedColRef.current !== activeCol.id) return;
    if (skipNextSaveRef.current) {
      skipNextSaveRef.current = false;
      return;
    }
    const prev = loadPushTrainPrefs();
    savePushTrainPrefs({
      ...prev,
      serverId,
      rank,
      epochs,
      megapixels,
      sampleAtFirst,
      sampleMaxOutputs,
      sampleEveryNEpochs,
      fizgigPreset,
      overridesDraft,
      byDataset: {
        ...(prev.byDataset || {}),
        [activeCol.id]: {
          loraName: loraName.trim(),
          loraVersion: loraVersion.trim(),
          valCollectionId,
          trainMode,
          family,
          fizgigPreset,
        },
      },
    });
  }, [
    open,
    activeCol?.id,
    serverId,
    rank,
    epochs,
    megapixels,
    sampleAtFirst,
    sampleMaxOutputs,
    sampleEveryNEpochs,
    fizgigPreset,
    overridesDraft,
    loraName,
    loraVersion,
    valCollectionId,
    trainMode,
    family,
  ]);

  // Auto-select first matching validation collection when mode changes if previous choice doesn't match
  useEffect(() => {
    if (!open) return;
    if (valCollectionId && matchingValCollections.some((c) => c.id === valCollectionId)) {
      return;
    }
    setValCollectionId(matchingValCollections[0]?.id || '');
  }, [open, expectedValType, matchingValCollections]);

  // Fetch schema families from backend for selected server
  useEffect(() => {
    if (!open || !serverId) return;
    let alive = true;
    apiClient
      .getTrainingSchema(serverId)
      .then((res) => {
        if (!alive) return;
        setSchemaOnline(Boolean(res.online));
        setSchemaSourceName(res.serverName || '');
        if (Array.isArray(res.families) && res.families.length > 0) {
          setFamilies(res.families);
          setFamily((prev) => {
            if (res.families.some((f) => f.key === prev)) return prev;
            if (activeCol?.datasetType === 'i2i') {
              return (
                res.families.find((f) => f.key === 'moss_image' && f.supportsEdit)?.key ||
                res.families.find((f) => f.supportsEdit)?.key ||
                res.families[0].key
              );
            }
            return (
              res.families.find((f) => f.key === 'krea2')?.key || res.families[0].key
            );
          });
        }
      })
      .catch(() => {
        if (alive) {
          setSchemaOnline(false);
          setSchemaSourceName('');
        }
      });
    return () => {
      alive = false;
    };
  }, [open, serverId]);

  const orderedFamilies = useMemo(() => {
    if (effectiveMode !== 'i2i') return families;
    return [...families].sort((a, b) => {
      const score = (f: TrainingFamilyOption) =>
        f.key === 'moss_image' && f.supportsEdit ? 0 : f.supportsEdit ? 1 : 2;
      return score(a) - score(b);
    });
  }, [families, effectiveMode]);

  const activeFamilyMeta = useMemo(
    () => orderedFamilies.find((f) => f.key === family) || orderedFamilies[0],
    [orderedFamilies, family]
  );

  const megapixelChoices = useMemo(() => {
    const raw = activeFamilyMeta?.megapixelChoices;
    return Array.isArray(raw) && raw.length > 0 ? raw : DEFAULT_MP_CHOICES;
  }, [activeFamilyMeta]);

  const familyPresets = useMemo(
    () => (Array.isArray(activeFamilyMeta?.presets) ? activeFamilyMeta!.presets! : []),
    [activeFamilyMeta]
  );

  const familyAdvancedFields = useMemo(
    () => (Array.isArray(activeFamilyMeta?.advancedFields) ? activeFamilyMeta!.advancedFields! : []),
    [activeFamilyMeta]
  );

  const fieldByKey = useMemo(() => {
    const map = new Map<string, (typeof familyAdvancedFields)[number]>();
    for (const f of familyAdvancedFields) map.set(f.key, f);
    return map;
  }, [familyAdvancedFields]);

  const activeFizgigPresetObj = useMemo(
    () =>
      (fizgigPreset
        ? familyPresets.find((p) => p.name === fizgigPreset)
        : undefined) || familyPresets[0] || null,
    [familyPresets, fizgigPreset]
  );

  const effectiveDefaultMap = useMemo(() => {
    const map = new Map<string, string | number | boolean>();
    for (const f of familyAdvancedFields) {
      if (f.default !== null && f.default !== undefined && String(f.default) !== '') {
        map.set(f.key, f.default);
      }
    }
    const presetVals = activeFizgigPresetObj?.values;
    if (presetVals && typeof presetVals === 'object') {
      for (const [k, v] of Object.entries(presetVals)) {
        if (v !== null && v !== undefined && String(v) !== '') {
          map.set(k, v);
        }
      }
    }
    return map;
  }, [familyAdvancedFields, activeFizgigPresetObj]);

  const hasBaselineValues = effectiveDefaultMap.size > 0;

  const formatDefaultText = (key: string, fallback = '未知（按远端）'): string => {
    const raw = effectiveDefaultMap.get(key);
    if (raw === undefined) return fallback;
    if (typeof raw === 'boolean') return raw ? '开启' : '关闭';
    const text = String(raw).trim();
    if (!text) return fallback;
    const lowered = text.toLowerCase();
    if (lowered === 'true') return '开启';
    if (lowered === 'false') return '关闭';
    return text.length > 26 ? `${text.slice(0, 24)}…` : text;
  };

  const defaultLabel = (key: string, fallback?: string): string =>
    `默认：${formatDefaultText(key, fallback)}`;

  const dynamicFieldsByGroup = useMemo(() => {
    const buckets = {
      optimizer: [] as typeof familyAdvancedFields,
      memory: [] as typeof familyAdvancedFields,
      save: [] as typeof familyAdvancedFields,
      sample: [] as typeof familyAdvancedFields,
    };
    for (const f of familyAdvancedFields) {
      if (CORE_OVERRIDE_KEYS.has(f.key)) continue;
      if (f.group === 'lora' || f.group === 'memory') buckets.memory.push(f);
      else if (f.group === 'save') buckets.save.push(f);
      else if (f.group === 'sample') buckets.sample.push(f);
      else buckets.optimizer.push(f);
    }
    return buckets;
  }, [familyAdvancedFields]);

  const renderDynamicField = (field: (typeof familyAdvancedFields)[number]) => (
    <label key={field.key} className="server-config-field">
      <span style={{ fontSize: 11.5 }} title={`${field.label} (${field.key})`}>
        {field.label}
      </span>
      {field.choices.length > 0 ? (
        <select
          className="flow-select form-field"
          style={{ height: 32 }}
          value={overridesDraft[field.key] || ''}
          onChange={(e) => setOverrideField(field.key, e.target.value)}
        >
          <option value="">{defaultLabel(field.key)}</option>
          {field.choices.map((c) => (
            <option key={c} value={c}>
              {c}
            </option>
          ))}
        </select>
      ) : field.kind === 'check' ? (
        <select
          className="flow-select form-field"
          style={{ height: 32 }}
          value={overridesDraft[field.key] || ''}
          onChange={(e) => setOverrideField(field.key, e.target.value)}
        >
          <option value="">{defaultLabel(field.key)}</option>
          <option value="true">开启</option>
          <option value="false">关闭</option>
        </select>
      ) : (
        <input
          className="server-config-input"
          style={{ height: 32 }}
          placeholder={defaultLabel(field.key)}
          value={overridesDraft[field.key] || ''}
          onChange={(e) => setOverrideField(field.key, e.target.value)}
        />
      )}
    </label>
  );

  const precisionChoices = useMemo(() => {
    const row = fieldByKey.get('FAMILY_PRECISION');
    return row && row.choices.length > 0 ? row.choices : DEFAULT_PRECISION_CHOICES;
  }, [fieldByKey]);

  const activeOverrideEntries = useMemo(
    () => Object.entries(overridesDraft).filter(([, v]) => String(v ?? '').trim() !== ''),
    [overridesDraft]
  );

  const overrideSummary = useMemo(() => {
    const tags: string[] = [];
    if (overridesDraft.LEARNING_RATE?.trim()) tags.push(`LR ${overridesDraft.LEARNING_RATE.trim()}`);
    if (overridesDraft.FAMILY_PRECISION?.trim()) tags.push(overridesDraft.FAMILY_PRECISION.trim());
    if (overridesDraft.BATCH_SIZE?.trim()) tags.push(`Batch ${overridesDraft.BATCH_SIZE.trim()}`);
    if (overridesDraft.NETWORK_ALPHA?.trim()) tags.push(`Alpha ${overridesDraft.NETWORK_ALPHA.trim()}`);
    return tags;
  }, [overridesDraft]);

  const setOverrideField = (key: string, value: string) => {
    setOverridesDraft((prev) => {
      const next = { ...prev };
      if (!value.trim()) delete next[key];
      else next[key] = value;
      return next;
    });
  };

  useEffect(() => {
    if (!megapixelChoices.includes(megapixels)) {
      setMegapixels(
        megapixelChoices.includes('1.0')
          ? '1.0'
          : megapixelChoices.includes('1.05')
            ? '1.05'
            : megapixelChoices[0] || '1.0'
      );
    }
  }, [megapixelChoices, megapixels]);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape' || e.isComposing || e.keyCode === 229) return;
      e.preventDefault();
      e.stopImmediatePropagation();
      onClose();
    };
    window.addEventListener('keydown', onKey, true);
    return () => window.removeEventListener('keydown', onKey, true);
  }, [open, onClose]);

  if (!open) return null;

  if (!activeCol) {
    return (
      <div className="flow-modal-backdrop" onClick={onClose}>
        <div className="flow-modal-card" style={{ width: 420, padding: 22, gap: 14 }} onClick={(e) => e.stopPropagation()}>
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
            <span style={{ fontFamily: 'var(--font-display)', fontSize: 16, fontWeight: 500 }}>
              推送训练
            </span>
            <button type="button" className="mini-icon-btn" onClick={onClose}>
              <MaterialIcon name="close" size={18} />
            </button>
          </div>
          <div style={{ fontSize: 13, color: 'rgba(255,255,255,0.68)' }}>
            暂无可推送的训练集（T2I 训练集 / I2I 训练集）。请先创建训练集或在「数据集配置」中调整集合类型。
          </div>
          <div style={{ display: 'flex', justifyContent: 'flex-end' }}>
            <button type="button" className="editor-primary-pill" onClick={onClose}>
              知道了
            </button>
          </div>
        </div>
      </div>
    );
  }

  const totalCount = datasetAssets.length;
  const hrCount = datasetAssets.filter((a) => a.upscaled).length;
  const capCount = datasetAssets.filter((a) => a.captionStatus === 'done').length;
  const valConfiguredPrompts = selectedValImages.filter((a) => Boolean((a.caption || '').trim()));

  return (
    <div className="flow-modal-backdrop" onClick={onClose}>
      <div
        className="flow-modal-card push-train-modal"
        onClick={(e) => e.stopPropagation()}
      >
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <MaterialIcon name="rocket_launch" size={20} style={{ color: '#a8c7fa' }} />
            <span style={{ fontFamily: 'var(--font-display)', fontSize: 17, fontWeight: 500 }}>
              推送训练
            </span>
          </div>
          <button type="button" className="mini-icon-btn" onClick={onClose}>
            <MaterialIcon name="close" size={18} />
          </button>
        </div>

        {/* Target Dataset & LoRA Name / Version */}
        {(() => {
          const cleanBase = (loraName.trim() || activeCol.name).replace(/_+$/, '');
          const cleanVer = loraVersion.trim().replace(/^_+/, '');
          const finalPreview = cleanVer ? `${cleanBase}_${cleanVer}` : cleanBase;
          return (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
              {!lockDataset && (
                <div>
                  <div style={{ fontSize: 12, color: 'rgba(255,255,255,0.6)', marginBottom: 6 }}>
                    选择训练集 ({trainingCollections.length})
                  </div>
                  <select
                    className="flow-select form-field"
                    aria-label="选择推送训练的数据集"
                    value={activeCol.id}
                    onChange={(e) => setSelectedDatasetId(e.target.value)}
                  >
                    {trainingCollections.map((c) => (
                      <option key={c.id} value={c.id}>
                        {c.name} ({getDatasetTypeMeta(c.datasetType).shortLabel})
                      </option>
                    ))}
                  </select>
                </div>
              )}
              <div style={{ display: 'grid', gridTemplateColumns: '1.5fr 0.7fr', gap: 12 }}>
                <div>
                  <div style={{ fontSize: 12, color: 'rgba(255,255,255,0.6)', marginBottom: 6 }}>
                    LoRA 名称
                  </div>
                  <input
                    type="text"
                    className="server-config-input"
                    value={loraName}
                    onChange={(e) => setLoraName(e.target.value)}
                    placeholder="rmstyle"
                  />
                </div>
                <div>
                  <div style={{ fontSize: 12, color: 'rgba(255,255,255,0.6)', marginBottom: 6 }}>
                    版本
                  </div>
                  <input
                    type="text"
                    className="server-config-input"
                    value={loraVersion}
                    onChange={(e) => setLoraVersion(e.target.value)}
                    placeholder="v1"
                  />
                </div>
              </div>
              <div
                style={{
                  display: 'flex',
                  flexDirection: 'column',
                  gap: 3,
                  fontSize: 11.5,
                  color: 'rgba(255,255,255,0.5)',
                  lineHeight: 1.45,
                  wordBreak: 'break-all',
                }}
              >
                {lockDataset && (
                  <div>
                    训练集：<span style={{ color: 'rgba(255,255,255,0.86)' }}>{activeCol.name}</span>
                  </div>
                )}
                <div>
                  最终产物：
                  <code style={{ color: '#a8c7fa' }}>{finalPreview}.safetensors</code>
                </div>
                <div>
                  HF 归档：
                  <code>
                    {cleanBase}/{cleanVer || 'v1'}/
                  </code>
                </div>
              </div>
            </div>
          );
        })()}

        <div
          style={{
            padding: '10px 12px',
            borderRadius: 12,
            background: 'rgba(255,255,255,0.04)',
            border: '1px solid rgba(255,255,255,0.08)',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            fontSize: 12.5,
            flexWrap: 'wrap',
            gap: 8,
          }}
        >
          <span>
            触发词：{activeCol.triggerWord || '未配置'}
            {activeCol.triggerWord?.trim() && totalCount > 0 && (() => {
              const trig = activeCol.triggerWord.trim();
              const isAsciiToken = /^[A-Za-z0-9_.\-\s]+$/.test(trig);
              const escaped = trig.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
              const re = isAsciiToken ? new RegExp(`(?<!\\w)${escaped}(?!\\w)`, 'i') : null;
              const matched = datasetAssets.filter((a) => {
                const txt = (a.caption || '').trim();
                if (!txt) return false;
                return re ? re.test(txt) : txt.toLowerCase().includes(trig.toLowerCase());
              }).length;
              const missing = totalCount - matched;
              return (
                <span
                  style={{
                    marginLeft: 6,
                    fontSize: 11.5,
                    color: missing === 0 ? '#34d399' : '#fdd663',
                  }}
                >
                  {missing === 0
                    ? `（${matched}/${totalCount} 已含）`
                    : `（已含 ${matched}/${totalCount}，推送时首位补齐 ${missing} 条）`}
                </span>
              );
            })()}
          </span>
          <span>
            {activeCol.datasetType === 'i2i' ? `配对 ${totalCount} 对` : `图片 ${totalCount} 张`} · HR{' '}
            {hrCount}/{totalCount} · 打标 {capCount}/{totalCount}
          </span>
        </div>

        {/* Server + Family + Mode */}
        <div style={{ display: 'grid', gridTemplateColumns: '1.15fr 1fr 0.85fr', gap: 10 }}>
          <div>
            <div style={{ fontSize: 12, color: 'rgba(255,255,255,0.6)', marginBottom: 6 }}>
              目标训练服务器
            </div>
            <select
              className="flow-select form-field"
              aria-label="选择目标训练服务器"
              value={serverId}
              onChange={(e) => setServerId(e.target.value)}
            >
              {trainServers.map((s) => (
                <option key={s.id} value={s.id}>
                  {s.name} ({s.status === 'online' ? '在线' : '离线'} · {s.gpu || 'GPU'})
                </option>
              ))}
            </select>
          </div>
          <div>
            <div
              style={{
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'space-between',
                fontSize: 12,
                color: 'rgba(255,255,255,0.6)',
                marginBottom: 6,
              }}
            >
              <span>基座模型 (Family)</span>
              <span
                style={{ fontSize: 11, color: schemaOnline ? '#34d399' : 'rgba(255,255,255,0.45)' }}
                title={
                  schemaOnline
                    ? `来自 ${schemaSourceName || 'Fizgig'} /api/schema`
                    : '所选节点离线，显示本地兜底模型列表'
                }
              >
                {schemaOnline ? `● ${schemaSourceName || 'Fizgig'} /api/schema` : '离线兜底列表'}
              </span>
            </div>
            <select
              className="flow-select form-field"
              aria-label="选择基座模型系列"
              value={family}
              onChange={(e) => setFamily(e.target.value)}
            >
              {orderedFamilies.map((f) => (
                <option key={f.key} value={f.key}>
                  {f.key === 'moss_image' && f.supportsEdit
                    ? `${f.displayName}（支持 Edit / I2I）`
                    : f.supportsEdit
                      ? `${f.displayName}（支持 I2I / Edit）`
                      : f.displayName}
                </option>
              ))}
            </select>
          </div>
          <div>
            <div style={{ fontSize: 12, color: 'rgba(255,255,255,0.6)', marginBottom: 6 }}>
              训练模式
            </div>
            <div className="segmented-group" style={{ gridTemplateColumns: 'repeat(3, 1fr)' }}>
              {(['auto', 't2i', 'i2i'] as const).map((m) => (
                <button
                  key={m}
                  type="button"
                  className={`segmented-btn ${trainMode === m ? 'active' : ''}`}
                  onClick={() => setTrainMode(m)}
                >
                  {m.toUpperCase()}
                </button>
              ))}
            </div>
          </div>
        </div>

        <div style={{ display: 'grid', gridTemplateColumns: '1fr 0.9fr 1fr', gap: 12 }}>
          <div>
            <div style={{ fontSize: 12, color: 'rgba(255,255,255,0.6)', marginBottom: 6 }}>
              LoRA Rank
            </div>
            <div className="segmented-group" style={{ gridTemplateColumns: 'repeat(4, 1fr)' }}>
              {[8, 16, 32, 64].map((r) => (
                <button
                  key={r}
                  type="button"
                  className={`segmented-btn ${rank === r ? 'active' : ''}`}
                  onClick={() => setRank(r)}
                >
                  r{r}
                </button>
              ))}
            </div>
          </div>
          <div>
            <div style={{ fontSize: 12, color: 'rgba(255,255,255,0.6)', marginBottom: 6 }}>
              训练分辨率 (MP)
            </div>
            <select
              className="flow-select form-field"
              aria-label="选择训练分辨率"
              value={megapixels}
              onChange={(e) => setMegapixels(e.target.value)}
            >
              {megapixelChoices.map((mp) => (
                <option key={mp} value={mp}>
                  {MP_LABELS[mp] || `${mp} MP`}
                </option>
              ))}
            </select>
          </div>
          <div>
            <div style={{ fontSize: 12, color: 'rgba(255,255,255,0.6)', marginBottom: 6 }}>
              总 Epochs ({epochs})
            </div>
            <input
              type="range"
              min={6}
              max={48}
              step={2}
              value={epochs}
              onChange={(e) => setEpochs(Number(e.target.value))}
              style={{ width: '100%', accentColor: '#a8c7fa', marginTop: 8 }}
            />
          </div>
        </div>

        {/* Validation Collection Selector (Replaces Manual Ref Picker & Prompt Textarea) */}
        <div className="sample-test-panel">
          <div className="sample-test-head">
            <div>
              <div style={{ fontSize: 13, fontWeight: 600 }}>
                训练采样验证集 ({effectiveMode === 'i2i' ? 'I2I 验证集' : 'T2I 验证集'})
              </div>
              <div style={{ fontSize: 11.5, color: 'rgba(255,255,255,0.58)' }}>
                {effectiveMode === 'i2i'
                  ? '直接选用已配好每图编辑提示词的 I2I 验证集，不再在此手动挑图或填词'
                  : '直接选用 T2I 验证集内的提示词执行采样测试，留空则按训练集打标自动采样'}
              </div>
            </div>
          </div>

          <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
            <select
              className="flow-select form-field"
              style={{ flex: 1, minWidth: 200 }}
              aria-label="选择训练采样验证集"
              value={valCollectionId}
              onChange={(e) => setValCollectionId(e.target.value)}
            >
              <option value="">不使用验证集（按数据集打标自动采样）</option>
              {matchingValCollections.map((vc) => {
                const imgs = getValImages(vc.id);
                const capCnt = imgs.filter((a) => Boolean((a.caption || '').trim())).length;
                return (
                  <option key={vc.id} value={vc.id}>
                    {vc.name}（{imgs.length} 图 · 已配词 {capCnt}/{imgs.length}）
                  </option>
                );
              })}
            </select>

            {selectedValCol && onOpenCollection && (
              <button
                type="button"
                className="pairing-btn"
                style={{ height: 36 }}
                onClick={() => onOpenCollection(selectedValCol.id)}
              >
                <MaterialIcon name="edit" size={14} style={{ color: '#a8c7fa' }} />
                <span>去编辑验证集</span>
              </button>
            )}

            {onCreateValidationCollection && (
              <button
                type="button"
                className="pairing-btn"
                style={{ height: 36 }}
                disabled={creatingVal}
                onClick={async () => {
                  setCreatingVal(true);
                  try {
                    await onCreateValidationCollection(
                      `${activeCol.name}_val`,
                      expectedValType
                    );
                  } finally {
                    setCreatingVal(false);
                  }
                }}
              >
                <MaterialIcon name="create_new_folder" size={14} style={{ color: '#fbbf24' }} />
                <span>+ 新建{effectiveMode === 'i2i' ? 'I2I' : 'T2I'}验证集</span>
              </button>
            )}
          </div>

          {selectedValCol && (
            <div
              style={{
                padding: '9px 11px',
                borderRadius: 10,
                background: 'rgba(255,255,255,0.03)',
                border: '1px solid rgba(255,255,255,0.08)',
                display: 'flex',
                flexDirection: 'column',
                gap: 8,
              }}
            >
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', fontSize: 12, flexWrap: 'wrap', gap: 6 }}>
                <span>
                  已关联：{selectedValCol.name} ·{' '}
                  {effectiveMode === 'i2i'
                    ? `${selectedValImages.length} 张参考图（一一对应提示词）`
                    : `${valConfiguredPrompts.length} 条验证提示词`}
                </span>
                <span style={{ color: '#34d399', fontSize: 11.5 }}>
                  预计单轮出图 {Math.min(
                    effectiveMode === 'i2i' ? selectedValImages.length || 1 : valConfiguredPrompts.length || 1,
                    sampleMaxOutputs
                  )} 张
                </span>
              </div>

              {selectedValImages.length > 0 && (
                <div className="val-preview-strip">
                  {selectedValImages.slice(0, 10).map((img) => {
                    const hasPrompt = Boolean((img.caption || '').trim());
                    return (
                      <div
                        key={img.id}
                        className="val-preview-thumb"
                        title={
                          hasPrompt
                            ? `${img.title}：${img.caption}`
                            : `${img.title}（未配置提示词）`
                        }
                      >
                        <img src={img.thumbnailUrl} alt={img.title} />
                        <span className={`val-preview-dot ${hasPrompt ? '' : 'missing'}`} />
                      </div>
                    );
                  })}
                  {selectedValImages.length > 10 && (
                    <span style={{ fontSize: 11.5, color: 'rgba(255,255,255,0.55)' }}>
                      +{selectedValImages.length - 10}
                    </span>
                  )}
                </div>
              )}

              {(selectedValImages.length === 0 ||
                valConfiguredPrompts.length < selectedValImages.length) && (
                <div style={{ fontSize: 11.5, color: '#fdd663' }}>
                  ⚠{' '}
                  {selectedValImages.length === 0
                    ? '该验证集暂无图像，可点击「去编辑验证集」添加图像并填写每图提示词。'
                    : `还有 ${
                        selectedValImages.length - valConfiguredPrompts.length
                      } 张验证图尚未填写提示词，未配置项将回退使用默认提示词。`}
                </div>
              )}
            </div>
          )}

          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr 1.15fr', gap: 10, alignItems: 'end' }}>
            <label className="server-config-field">
              <span style={{ fontSize: 11.5 }}>单轮采样上限</span>
              <input
                type="number"
                min={1}
                max={24}
                className="server-config-input"
                style={{ height: 32 }}
                value={sampleMaxOutputs}
                onChange={(e) =>
                  setSampleMaxOutputs(Math.max(1, Math.min(24, Number(e.target.value) || 6)))
                }
              />
            </label>
            <label className="server-config-field">
              <span style={{ fontSize: 11.5 }}>每隔 N Epoch 采样</span>
              <input
                type="number"
                min={0}
                max={50}
                className="server-config-input"
                style={{ height: 32 }}
                value={sampleEveryNEpochs}
                onChange={(e) =>
                  setSampleEveryNEpochs(Math.max(0, Math.min(50, Number(e.target.value) || 0)))
                }
              />
            </label>
            <label
              style={{
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'space-between',
                height: 32,
                padding: '0 10px',
                borderRadius: 10,
                background: 'rgba(255, 255, 255, 0.04)',
                border: '1px solid rgba(255, 255, 255, 0.12)',
                fontSize: 12,
                cursor: 'pointer',
              }}
              title="开启后在正式训练第 0 步（训练开始前）先输出一组基线对比采样图"
            >
              <span>首轮训练前采样</span>
              <input
                type="checkbox"
                aria-label="首轮训练前采样"
                checked={sampleAtFirst}
                onChange={(e) => setSampleAtFirst(e.target.checked)}
              />
            </label>
            {(() => {
              const selSrv = trainServers.find((s) => s.id === serverId);
              const isModalSrv =
                selSrv?.kind === 'modal' ||
                selSrv?.kind === 'colab' ||
                Boolean(selSrv?.url?.includes('.modal.run'));
              if (isModalSrv) return null;
              return (
                <label
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'space-between',
                    gap: 8,
                    height: 32,
                    padding: '0 10px',
                    borderRadius: 10,
                    background: shutdownAfterTrain
                      ? 'rgba(242, 139, 130, 0.12)'
                      : 'rgba(255, 255, 255, 0.04)',
                    border: shutdownAfterTrain
                      ? '1px solid rgba(242, 139, 130, 0.35)'
                      : '1px solid rgba(255, 255, 255, 0.12)',
                    fontSize: 12,
                    cursor: 'pointer',
                  }}
                  title="训练（及 HF 归档）完成后通过 SSH 自动关闭该 Linux 训练机（需目标机支持免密 sudo shutdown 或 systemctl poweroff）"
                >
                  <span>结束后关机</span>
                  <input
                    type="checkbox"
                    aria-label="训练结束后关机"
                    checked={shutdownAfterTrain}
                    onChange={(e) => setShutdownAfterTrain(e.target.checked)}
                  />
                </label>
              );
            })()}
          </div>
        </div>

        {/* Collapsible Advanced Training Options */}
        <div className="train-adv-panel">
          <div className="train-adv-head">
            <button
              type="button"
              className="train-adv-toggle"
              aria-expanded={advancedOpen}
              onClick={() => setAdvancedOpen((v) => !v)}
            >
              <div style={{ display: 'inline-flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                <MaterialIcon
                  name={advancedOpen ? 'expand_less' : 'expand_more'}
                  size={16}
                  style={{ color: 'rgba(255,255,255,0.65)' }}
                />
                <span>高级训练选项</span>
                <span
                  className="forge-micro-badge"
                  style={{
                    color: activeOverrideEntries.length > 0 ? '#a8c7fa' : 'rgba(255,255,255,0.5)',
                    borderColor:
                      activeOverrideEntries.length > 0
                        ? 'rgba(168,199,250,0.45)'
                        : 'rgba(255,255,255,0.14)',
                  }}
                >
                  {activeOverrideEntries.length > 0
                    ? `已自定义 ${activeOverrideEntries.length} 项`
                    : '全部沿用预设'}
                </span>
                {!advancedOpen && overrideSummary.length > 0 && (
                  <span style={{ fontSize: 11.5, fontWeight: 400, color: 'rgba(255,255,255,0.52)' }}>
                    {overrideSummary.join(' · ')}
                  </span>
                )}
              </div>
            </button>
            {(activeOverrideEntries.length > 0 || fizgigPreset) && (
              <button
                type="button"
                className="pairing-btn"
                style={{ height: 24, fontSize: 11.5, padding: '0 8px' }}
                onClick={() => {
                  setOverridesDraft({});
                  setFizgigPreset('');
                }}
              >
                恢复默认
              </button>
            )}
          </div>

          {advancedOpen && (
            <div className="train-adv-body">
              <div className="train-adv-baseline-note">
                {hasBaselineValues ? (
                  <>
                    留空项将采用{' '}
                    <strong>
                      {activeFizgigPresetObj
                        ? `${activeFamilyMeta?.displayName || family} · ${activeFizgigPresetObj.name}`
                        : activeFamilyMeta?.displayName || family}
                    </strong>{' '}
                    的默认值（已在每个输入框/下拉框占位中显示实际值）。
                  </>
                ) : (
                  <>
                    当前未加载到 <strong>{activeFamilyMeta?.displayName || family}</strong> 的远端 schema
                    默认值；留空项仍会按远端系列预设执行，连接在线 Fizgig 后可显示具体默认值。
                  </>
                )}
              </div>
              <div>
                <div className="train-adv-group-title">优化器与学习率</div>
                <div className="train-adv-grid">
                  <label className="server-config-field">
                    <span style={{ fontSize: 11.5 }} title="LEARNING_RATE">学习率 (LR)</span>
                    <input
                      className="server-config-input"
                      style={{ height: 32 }}
                      placeholder={defaultLabel('LEARNING_RATE', '如 1e-4')}
                      value={overridesDraft.LEARNING_RATE || ''}
                      onChange={(e) => setOverrideField('LEARNING_RATE', e.target.value)}
                    />
                  </label>
                  <label className="server-config-field">
                    <span style={{ fontSize: 11.5 }} title="ADAPTIVE_LR">自适应学习率</span>
                    <select
                      className="flow-select form-field"
                      style={{ height: 32 }}
                      value={overridesDraft.ADAPTIVE_LR || ''}
                      onChange={(e) => setOverrideField('ADAPTIVE_LR', e.target.value)}
                    >
                      <option value="">{defaultLabel('ADAPTIVE_LR')}</option>
                      <option value="true">开启</option>
                      <option value="false">关闭</option>
                    </select>
                  </label>
                  <label className="server-config-field">
                    <span style={{ fontSize: 11.5 }} title="MAX_GRAD_NORM">梯度裁剪 (Max Grad Norm)</span>
                    <input
                      type="number"
                      step="0.1"
                      min="0"
                      className="server-config-input"
                      style={{ height: 32 }}
                      placeholder={defaultLabel('MAX_GRAD_NORM', '如 1.0')}
                      value={overridesDraft.MAX_GRAD_NORM || ''}
                      onChange={(e) => setOverrideField('MAX_GRAD_NORM', e.target.value)}
                    />
                  </label>
                  <label className="server-config-field">
                    <span style={{ fontSize: 11.5 }} title="SEED">随机种子 (Seed)</span>
                    <input
                      type="number"
                      step="1"
                      min="0"
                      className="server-config-input"
                      style={{ height: 32 }}
                      placeholder={defaultLabel('SEED', '随机')}
                      value={overridesDraft.SEED || ''}
                      onChange={(e) => setOverrideField('SEED', e.target.value)}
                    />
                  </label>
                  {dynamicFieldsByGroup.optimizer.map(renderDynamicField)}
                </div>
                {dynamicFieldsByGroup.optimizer.length === 0 && (
                  <div style={{ fontSize: 11, color: 'rgba(255,255,255,0.44)', marginTop: 6 }}>
                    优化器 / LR 调度器选项将在连接到 Fizgig 并加载该系列 schema 后动态露出。
                  </div>
                )}
              </div>

              <div>
                <div className="train-adv-group-title">LoRA 与 Batch / 显存</div>
                <div className="train-adv-grid">
                  <label className="server-config-field">
                    <span style={{ fontSize: 11.5 }} title="NETWORK_ALPHA">Network Alpha</span>
                    <input
                      type="number"
                      step="1"
                      min="0"
                      className="server-config-input"
                      style={{ height: 32 }}
                      placeholder={defaultLabel('NETWORK_ALPHA', `常与 Rank 相同 (r${rank})`)}
                      value={overridesDraft.NETWORK_ALPHA || ''}
                      onChange={(e) => setOverrideField('NETWORK_ALPHA', e.target.value)}
                    />
                  </label>
                  <label className="server-config-field">
                    <span style={{ fontSize: 11.5 }} title="BATCH_SIZE">Batch Size</span>
                    <input
                      type="number"
                      step="1"
                      min="1"
                      className="server-config-input"
                      style={{ height: 32 }}
                      placeholder={defaultLabel('BATCH_SIZE', '如 1')}
                      value={overridesDraft.BATCH_SIZE || ''}
                      onChange={(e) => setOverrideField('BATCH_SIZE', e.target.value)}
                    />
                  </label>
                  <label className="server-config-field">
                    <span style={{ fontSize: 11.5 }} title="GRADIENT_ACCUMULATION">梯度累积</span>
                    <input
                      type="number"
                      step="1"
                      min="1"
                      className="server-config-input"
                      style={{ height: 32 }}
                      placeholder={defaultLabel('GRADIENT_ACCUMULATION', '如 1')}
                      value={overridesDraft.GRADIENT_ACCUMULATION || ''}
                      onChange={(e) => setOverrideField('GRADIENT_ACCUMULATION', e.target.value)}
                    />
                  </label>
                  <label className="server-config-field">
                    <span style={{ fontSize: 11.5 }} title="FAMILY_PRECISION">基座精度</span>
                    <select
                      className="flow-select form-field"
                      style={{ height: 32 }}
                      value={overridesDraft.FAMILY_PRECISION || ''}
                      onChange={(e) => setOverrideField('FAMILY_PRECISION', e.target.value)}
                    >
                      <option value="">{defaultLabel('FAMILY_PRECISION', 'auto')}</option>
                      {precisionChoices.map((c) => (
                        <option key={c} value={c}>
                          {c}
                        </option>
                      ))}
                    </select>
                  </label>
                  {dynamicFieldsByGroup.memory.map(renderDynamicField)}
                </div>
              </div>

              <div>
                <div className="train-adv-group-title">保存与续训 Checkpoint</div>
                <div className="train-adv-grid">
                  <label className="server-config-field">
                    <span style={{ fontSize: 11.5 }} title="SAVE_EVERY_N_EPOCHS">每 N Epoch 保存 LoRA</span>
                    <input
                      type="number"
                      step="1"
                      min="1"
                      className="server-config-input"
                      style={{ height: 32 }}
                      placeholder={defaultLabel('SAVE_EVERY_N_EPOCHS', '如 1')}
                      value={overridesDraft.SAVE_EVERY_N_EPOCHS || ''}
                      onChange={(e) => setOverrideField('SAVE_EVERY_N_EPOCHS', e.target.value)}
                    />
                  </label>
                  <label className="server-config-field">
                    <span style={{ fontSize: 11.5 }} title="KEEP_LAST_N_STATES">保留最近 N 个 State</span>
                    <input
                      type="number"
                      step="1"
                      min="1"
                      className="server-config-input"
                      style={{ height: 32 }}
                      placeholder={defaultLabel('KEEP_LAST_N_STATES', '如 3')}
                      value={overridesDraft.KEEP_LAST_N_STATES || ''}
                      onChange={(e) => setOverrideField('KEEP_LAST_N_STATES', e.target.value)}
                    />
                  </label>
                  <label className="server-config-field">
                    <span style={{ fontSize: 11.5 }} title="SAVE_STATE_ON_TRAIN_END">结束时保存可续训 State</span>
                    <select
                      className="flow-select form-field"
                      style={{ height: 32 }}
                      value={overridesDraft.SAVE_STATE_ON_TRAIN_END || ''}
                      onChange={(e) => setOverrideField('SAVE_STATE_ON_TRAIN_END', e.target.value)}
                    >
                      <option value="">{defaultLabel('SAVE_STATE_ON_TRAIN_END', '开启')}</option>
                      <option value="true">开启</option>
                      <option value="false">关闭</option>
                    </select>
                  </label>
                  {dynamicFieldsByGroup.save.map(renderDynamicField)}
                </div>
              </div>

              <div>
                <div className="train-adv-group-title">验证采样细节</div>
                <div className="train-adv-grid">
                  <label className="server-config-field">
                    <span style={{ fontSize: 11.5 }} title="SAMPLE_STEPS">采样步数 (Steps)</span>
                    <input
                      type="number"
                      step="1"
                      min="1"
                      className="server-config-input"
                      style={{ height: 32 }}
                      placeholder={defaultLabel('SAMPLE_STEPS')}
                      value={overridesDraft.SAMPLE_STEPS || ''}
                      onChange={(e) => setOverrideField('SAMPLE_STEPS', e.target.value)}
                    />
                  </label>
                  <label className="server-config-field">
                    <span style={{ fontSize: 11.5 }} title="SAMPLE_CFG_SCALE">CFG Scale</span>
                    <input
                      type="number"
                      step="0.5"
                      min="0"
                      className="server-config-input"
                      style={{ height: 32 }}
                      placeholder={defaultLabel('SAMPLE_CFG_SCALE')}
                      value={overridesDraft.SAMPLE_CFG_SCALE || ''}
                      onChange={(e) => setOverrideField('SAMPLE_CFG_SCALE', e.target.value)}
                    />
                  </label>
                  <label className="server-config-field">
                    <span style={{ fontSize: 11.5 }} title="SAMPLE_SEED">采样种子</span>
                    <input
                      type="number"
                      step="1"
                      min="0"
                      className="server-config-input"
                      style={{ height: 32 }}
                      placeholder={defaultLabel('SAMPLE_SEED')}
                      value={overridesDraft.SAMPLE_SEED || ''}
                      onChange={(e) => setOverrideField('SAMPLE_SEED', e.target.value)}
                    />
                  </label>
                  {dynamicFieldsByGroup.sample.map(renderDynamicField)}
                </div>
              </div>
            </div>
          )}
        </div>

        <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
          <button type="button" style={{ padding: '0 14px', height: 34 }} onClick={onClose}>
            取消
          </button>
          <button
            type="button"
            className="editor-primary-pill"
            disabled={totalCount === 0}
            title={totalCount === 0 ? '该集合内暂无可训练素材' : undefined}
            onClick={() => {
              const cleanBase = (loraName.trim() || activeCol.name).replace(/_+$/, '');
              const cleanVer = loraVersion.trim().replace(/^_+/, '');
              const finalLoraName = cleanVer ? `${cleanBase}_${cleanVer}` : cleanBase;
              onSubmit({
                datasetId: activeCol.id,
                trainMode,
                family,
                loraName: finalLoraName,
                targetLora: cleanBase,
                serverId,
                rank,
                epochs,
                megapixels,
                lowResTestFirst: false,
                sampleAtFirst,
                valCollectionId: valCollectionId || null,
                samplePrompts: [],
                sampleMaxOutputs,
                sampleEveryNEpochs,
                preset: fizgigPreset || undefined,
                overrides: buildTypedOverrides(overridesDraft),
                shutdownAfterTrain,
              });
              onClose();
            }}
          >
            加入训练队列
          </button>
        </div>
      </div>
    </div>
  );
};
