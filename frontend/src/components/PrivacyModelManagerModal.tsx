import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { ApiError, apiClient } from '../services/apiClient';
import type {
  PrivacyDetectionManagedModel,
  PrivacyDetectionModelKind,
  PrivacyDetectionModelStatus,
} from '../types/flow';
import { MaterialIcon } from './MaterialIcon';
import { FilterSelect } from './FilterSelect';

interface PrivacyModelManagerModalProps {
  open: boolean;
  initialStatus: PrivacyDetectionModelStatus | null;
  onClose: () => void;
  onStatusChange: (status: PrivacyDetectionModelStatus) => void;
  onToast?: (message: string) => void;
}

interface BusyAction {
  action: 'download' | 'delete' | 'activate' | 'redownload';
  modelId?: string;
}

interface Feedback {
  tone: 'info' | 'success' | 'warning' | 'error';
  text: string;
}

const MODEL_NAME_RE = /^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$/;

function displayError(message: string | null | undefined): string {
  const text = String(message || '').trim();
  if (!text) return '';
  let sanitized = text.replace(
    /(?:\/(?:Users|tmp|var|private|home|root|opt)\/[^\s，。；;)]+|[A-Za-z]:\\[^\s，。；;)]+)/g,
    '[本地路径]'
  );
  sanitized = sanitized
    .replace(/(https?:\/\/)[^/@\s]+@/gi, '$1***@')
    .replace(
      /([?&](?:token|access_token|api_key|apikey|key|auth|signature|sig|password|secret)=)[^&\s]+/gi,
      '$1***'
    );
  return sanitized.length > 400 ? `${sanitized.slice(0, 400)}…` : sanitized;
}

function errorMessage(err: unknown): string {
  if (err instanceof Error) return displayError(err.message);
  return displayError(String(err));
}

function describeActionError(err: unknown): string {
  if (err instanceof ApiError) {
    const detail = errorMessage(err);
    if (err.status === 400) {
      if (/url|链接/i.test(detail)) return `URL 非法：${detail}`;
      if (/sha/i.test(detail)) return `SHA-256 格式无效：${detail}`;
      if (/名称/.test(detail)) return `模型名称无效：${detail}`;
      return `参数无效：${detail}`;
    }
    if (err.status === 409) {
      if (detail.includes('活跃检测任务')) {
        return `模型正被活跃任务使用：${detail}`;
      }
      if (detail.includes('已存在')) return `模型已存在：${detail}`;
      return `操作冲突：${detail}`;
    }
    if (err.status === 422) return `校验失败：${detail}`;
    if (err.status === 503) return `模型操作失败：${detail}`;
    if (err.status === 404) return `模型不存在：${detail}`;
    return `操作失败：${detail}`;
  }
  if (err instanceof TypeError) {
    return '请求失败，请确认 Studio 服务可用后重试。';
  }
  return `操作失败：${errorMessage(err)}`;
}

function formatBytes(value: number | null | undefined): string {
  if (value == null || !Number.isFinite(Number(value))) return '—';
  const bytes = Math.max(0, Number(value));
  if (bytes < 1024) return `${Math.round(bytes)} B`;
  const kb = bytes / 1024;
  if (kb < 1024) return `${kb.toFixed(1)} KB`;
  const mb = kb / 1024;
  if (mb < 1024) return `${mb.toFixed(2)} MB`;
  return `${(mb / 1024).toFixed(2)} GB`;
}

function shortHash(value: string | null | undefined): string {
  const hash = String(value || '').trim();
  if (!hash) return '—';
  return hash.length > 14 ? `${hash.slice(0, 12)}…` : hash;
}

function safeHttpUrl(value: string): string {
  const raw = String(value || '').trim();
  if (!raw) return '';
  try {
    const parsed = new URL(raw);
    if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') return '';
    if (!parsed.hostname) return '';
    return raw;
  } catch {
    return '';
  }
}

function validateDownloadForm(
  name: string,
  url: string,
  sha256: string
): string {
  const trimmedName = name.trim();
  if (!trimmedName) return '请输入模型名称。';
  if (trimmedName.length > 128) return '模型名称过长（最多 128 个字符）。';
  const stem = trimmedName.toLowerCase().endsWith('.pt')
    ? trimmedName.slice(0, -3)
    : trimmedName;
  if (!stem || !MODEL_NAME_RE.test(stem) || trimmedName.includes('..')) {
    return '模型名称只允许 ASCII 字母、数字、点、下划线和连字符，且以字母或数字开头（不能包含 ..）。';
  }
  const trimmedUrl = url.trim();
  if (!trimmedUrl) return '请输入模型下载链接。';
  if (
    trimmedUrl.length > 4096 ||
    /[\s\\]/.test(trimmedUrl) ||
    Array.from(trimmedUrl).some((ch) => ch.charCodeAt(0) < 32)
  ) {
    return 'URL 非法：链接不能包含空白、控制字符或反斜杠。';
  }
  let parsed: URL;
  try {
    parsed = new URL(trimmedUrl);
  } catch {
    return 'URL 非法：请输入有效的 http/https 链接。';
  }
  if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') {
    return 'URL 非法：仅支持 http:// 或 https:// 链接。';
  }
  if (!parsed.hostname) return 'URL 非法：缺少主机名。';
  let decodedPath = parsed.pathname || '';
  try {
    for (let i = 0; i < 3; i += 1) {
      const next = decodeURIComponent(decodedPath);
      if (next === decodedPath) break;
      decodedPath = next;
    }
  } catch {
    return 'URL 非法：链接编码无效。';
  }
  if (
    decodedPath.includes('\\') ||
    decodedPath
      .split('/')
      .filter(Boolean)
      .some((segment) => segment === '..' || segment.startsWith('..'))
  ) {
    return 'URL 非法：链接路径不能包含路径穿越。';
  }
  const trimmedSha = sha256.trim();
  if (trimmedSha && !/^[0-9a-fA-F]{64}$/.test(trimmedSha)) {
    return 'SHA-256 必须是 64 位十六进制字符串。';
  }
  return '';
}

function modelKindLabel(kind: PrivacyDetectionModelKind): string {
  return kind === 'seg' ? 'seg · 实例分割' : 'bbox · 回退检测';
}

interface ModelCardProps {
  model: PrivacyDetectionManagedModel;
  busy: BusyAction | null;
  confirmDelete: boolean;
  onRequestDelete: () => void;
  onCancelDelete: () => void;
  onConfirmDelete: () => void;
  onSetActive: (active: boolean) => void;
  onRedownload: () => void;
}

const ModelCard: React.FC<ModelCardProps> = ({
  model,
  busy,
  confirmDelete,
  onRequestDelete,
  onCancelDelete,
  onConfirmDelete,
  onSetActive,
  onRedownload,
}) => {
  const busyHere = Boolean(busy && busy.modelId === model.id);
  const anyBusy = Boolean(busy);
  const sourceUrl = safeHttpUrl(model.sourceUrl);
  const canRedownload = Boolean(
    (!model.exists || !model.verified) && (model.builtin || model.sourceUrl)
  );
  const canDelete = Boolean(
    model.exists || (!model.builtin && model.registered)
  );
  const activateDisabled = anyBusy || !model.available;
  const statusLabel = !model.exists
    ? '文件缺失'
    : model.verified
      ? '校验通过'
      : '校验失败';
  const statusTone = !model.exists
    ? 'missing'
    : model.verified
      ? 'ok'
      : 'error';
  const hashValue = model.sha256 || model.actualSha256;
  const hashMismatch = Boolean(
    model.sha256 &&
      model.actualSha256 &&
      model.sha256.toLowerCase() !== model.actualSha256.toLowerCase()
  );

  return (
    <article
      className={`privacy-model-card ${model.effective ? 'effective' : ''} ${
        !model.exists ? 'missing' : ''
      }`}
      data-model-id={model.id}
    >
      <div className="privacy-model-card-head">
        <div className="privacy-model-card-title">
          <strong title={model.name}>{model.name}</strong>
          <span className={`privacy-kind-badge ${model.kind}`}>
            {modelKindLabel(model.kind)}
          </span>
          <span className="privacy-model-origin">
            {model.builtin ? '内置预置' : '自定义本地'}
          </span>
        </div>
        <div className="privacy-model-badges">
          {model.effective && (
            <span className="privacy-model-badge effective">当前生效</span>
          )}
          {model.active && (
            <span className="privacy-model-badge active">已激活</span>
          )}
          <span className={`privacy-model-badge ${statusTone}`}>
            {statusLabel}
          </span>
        </div>
      </div>

      <div className="privacy-model-details">
        <div className="privacy-model-detail">
          <span>来源链接</span>
          {sourceUrl ? (
            <a
              href={sourceUrl}
              target="_blank"
              rel="noreferrer noopener"
              title={sourceUrl}
              className="privacy-model-source-link"
            >
              {sourceUrl.length > 56 ? `${sourceUrl.slice(0, 53)}…` : sourceUrl}
            </a>
          ) : (
            <em>无来源链接</em>
          )}
        </div>
        <div className="privacy-model-detail">
          <span>文件大小</span>
          <strong>{formatBytes(model.size ?? model.actualSize)}</strong>
        </div>
        <div className="privacy-model-detail">
          <span>SHA-256</span>
          <strong
            className="privacy-model-hash"
            title={hashValue || '无 SHA-256 记录'}
          >
            {shortHash(hashValue)}
          </strong>
        </div>
        <div className="privacy-model-detail">
          <span>文件名</span>
          <strong className="privacy-model-hash" title={model.relativePath}>
            {model.filename || '—'}
          </strong>
        </div>
      </div>

      {model.error && (
        <div className="privacy-model-error" role="status">
          <MaterialIcon name="error" size={15} />
          <span>
            {model.error}
            {hashMismatch && model.actualSha256
              ? `（实际 SHA-256：${shortHash(model.actualSha256)}）`
              : ''}
          </span>
        </div>
      )}

      {!model.exists && model.builtin && (
        <div className="privacy-hint">
          内置预置项仍会保留在清单中，可点击“重新下载”从固定 URL 恢复。
        </div>
      )}

      <div className="privacy-model-card-actions">
        <div className="privacy-model-card-action-group">
          {model.active ? (
            <button
              type="button"
              className="privacy-model-btn"
              disabled={anyBusy}
              onClick={() => onSetActive(false)}
            >
              <MaterialIcon
                name={busyHere && busy?.action === 'activate' ? 'progress_activity' : 'stop_circle'}
                size={15}
                className={busyHere && busy?.action === 'activate' ? 'spin' : undefined}
              />
              <span>{model.kind === 'seg' ? '停用' : '停用回退'}</span>
            </button>
          ) : (
            <button
              type="button"
              className="privacy-model-btn primary"
              disabled={activateDisabled}
              title={
                !model.available
                  ? '模型缺失或校验失败，无法激活'
                  : model.kind === 'seg'
                    ? '激活为优先使用的分割模型'
                    : '激活为 bbox 回退模型'
              }
              onClick={() => onSetActive(true)}
            >
              <MaterialIcon
                name={busyHere && busy?.action === 'activate' ? 'progress_activity' : 'check_circle'}
                size={15}
                className={busyHere && busy?.action === 'activate' ? 'spin' : undefined}
              />
              <span>{model.kind === 'seg' ? '激活' : '设为回退'}</span>
            </button>
          )}
          {canRedownload && (
            <button
              type="button"
              className="privacy-model-btn"
              disabled={anyBusy}
              onClick={onRedownload}
            >
              <MaterialIcon
                name={
                  busyHere && busy?.action === 'redownload'
                    ? 'progress_activity'
                    : 'download'
                }
                size={15}
                className={
                  busyHere && busy?.action === 'redownload' ? 'spin' : undefined
                }
              />
              <span>
                {busyHere && busy?.action === 'redownload'
                  ? '重新下载中…'
                  : '重新下载'}
              </span>
            </button>
          )}
        </div>

        {canDelete && (
          <div className="privacy-model-card-action-group">
            {confirmDelete ? (
              <div
                className="privacy-model-confirm"
                role="group"
                aria-label={`确认删除 ${model.name}`}
              >
                <span>确认删除本地文件？</span>
                <button
                  type="button"
                  className="privacy-model-btn danger"
                  disabled={anyBusy}
                  onClick={onConfirmDelete}
                >
                  <MaterialIcon
                    name={
                      busyHere && busy?.action === 'delete'
                        ? 'progress_activity'
                        : 'delete'
                    }
                    size={15}
                    className={
                      busyHere && busy?.action === 'delete' ? 'spin' : undefined
                    }
                  />
                  <span>
                    {busyHere && busy?.action === 'delete'
                      ? '删除中…'
                      : '确认删除'}
                  </span>
                </button>
                <button
                  type="button"
                  className="privacy-model-btn"
                  disabled={anyBusy}
                  onClick={onCancelDelete}
                >
                  取消
                </button>
              </div>
            ) : (
              <button
                type="button"
                className="privacy-model-btn danger"
                disabled={anyBusy}
                onClick={onRequestDelete}
              >
                <MaterialIcon name="delete" size={15} />
                <span>删除</span>
              </button>
            )}
          </div>
        )}
      </div>
    </article>
  );
};

export const PrivacyModelManagerModal: React.FC<
  PrivacyModelManagerModalProps
> = ({ open, initialStatus, onClose, onStatusChange, onToast }) => {
  const [status, setStatus] = useState<PrivacyDetectionModelStatus | null>(
    initialStatus
  );
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState('');
  const [name, setName] = useState('');
  const [url, setUrl] = useState('');
  const [kind, setKind] = useState<PrivacyDetectionModelKind>('seg');
  const [sha256, setSha256] = useState('');
  const [feedback, setFeedback] = useState<Feedback | null>(null);
  const [busy, setBusy] = useState<BusyAction | null>(null);
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null);
  const busyRef = useRef(false);

  const refreshStatus = useCallback(async (): Promise<PrivacyDetectionModelStatus | null> => {
    setLoading(true);
    setLoadError('');
    try {
      const next = await apiClient.getPrivacyDetectionModels();
      setStatus(next);
      onStatusChange(next);
      return next;
    } catch (err) {
      setLoadError(errorMessage(err));
      return null;
    } finally {
      setLoading(false);
    }
  }, [onStatusChange]);

  useEffect(() => {
    if (!open) return;
    if (initialStatus) setStatus(initialStatus);
    setConfirmDeleteId(null);
    void refreshStatus();
    // initialStatus is only a first-paint seed; refreshStatus is authoritative.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, refreshStatus]);

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== 'Escape' || event.isComposing || event.keyCode === 229) {
        return;
      }
      if (busy) return;
      event.preventDefault();
      event.stopImmediatePropagation();
      onClose();
    };
    window.addEventListener('keydown', onKeyDown, true);
    return () => window.removeEventListener('keydown', onKeyDown, true);
  }, [open, busy, onClose]);

  const models = useMemo(() => {
    const list = [...(status?.models || [])];
    const kindOrder: Record<string, number> = { seg: 0, bbox: 1 };
    list.sort((a, b) => {
      const kindDiff = (kindOrder[a.kind] ?? 9) - (kindOrder[b.kind] ?? 9);
      if (kindDiff !== 0) return kindDiff;
      if (a.builtin !== b.builtin) return a.builtin ? -1 : 1;
      return a.name.localeCompare(b.name);
    });
    return list;
  }, [status]);

  const effectiveSeg = useMemo(
    () => models.find((model) => model.kind === 'seg' && model.effective) || null,
    [models]
  );
  const effectiveBbox = useMemo(
    () => models.filter((model) => model.kind === 'bbox' && model.effective),
    [models]
  );
  const activeBboxCount = useMemo(
    () => models.filter((model) => model.kind === 'bbox' && model.active).length,
    [models]
  );

  const handleDownload = useCallback(
    async (event: React.FormEvent<HTMLFormElement>) => {
      event.preventDefault();
      if (busy || busyRef.current) return;
      const validation = validateDownloadForm(name, url, sha256);
      if (validation) {
        setFeedback({ tone: 'error', text: validation });
        return;
      }
      busyRef.current = true;
      const trimmedName = name.trim();
      const trimmedUrl = url.trim();
      const trimmedSha = sha256.trim().toLowerCase();
      setBusy({ action: 'download' });
      setFeedback({
        tone: 'info',
        text: `正在下载并校验模型“${trimmedName}”…`,
      });
      try {
        const result = await apiClient.downloadPrivacyDetectionModel({
          name: trimmedName,
          url: trimmedUrl,
          kind,
          ...(trimmedSha ? { sha256: trimmedSha } : {}),
        });
        const refreshed = await refreshStatus();
        const model = result.model || result.models?.[0];
        const modelName = model?.name || trimmedName;
        if (result.downloaded === false) {
          setFeedback({
            tone: 'success',
            text: `模型“${modelName}”已存在且校验通过，未重复下载。`,
          });
        } else {
          setFeedback({
            tone: 'success',
            text: `模型“${modelName}”下载并校验成功。`,
          });
          setName('');
          setUrl('');
          setSha256('');
          onToast?.(`模型“${modelName}”已下载并校验`);
        }
        if (!refreshed) {
          setFeedback({
            tone: 'warning',
            text: '模型已下载，但刷新本地清单失败，请点击“刷新”重试。',
          });
        }
      } catch (err) {
        setFeedback({ tone: 'error', text: describeActionError(err) });
        void refreshStatus();
      } finally {
        busyRef.current = false;
        setBusy(null);
      }
    },
    [busy, name, url, kind, sha256, refreshStatus, onToast]
  );

  const handleSetActive = useCallback(
    async (model: PrivacyDetectionManagedModel, active: boolean) => {
      if (busy || busyRef.current) return;
      busyRef.current = true;
      setBusy({ action: 'activate', modelId: model.id });
      setFeedback({
        tone: 'info',
        text: active
          ? `正在激活“${model.name}”…`
          : `正在停用“${model.name}”…`,
      });
      try {
        await apiClient.setPrivacyDetectionModelActive(model.id, active);
        await refreshStatus();
        let text = active
          ? `已激活“${model.name}”。`
          : `已停用“${model.name}”。`;
        if (!active && model.kind === 'seg') {
          text += ' 分割模型将回退到环境变量或缓存扫描。';
        } else if (!active && model.kind === 'bbox') {
          text += ' 若未激活其他 bbox，将使用内置 bbox 回退。';
        } else if (active && model.kind === 'seg') {
          text += ' 其他 seg 模型已自动停用。';
        }
        setFeedback({ tone: 'success', text });
        onToast?.(
          active ? `已激活模型“${model.name}”` : `已停用模型“${model.name}”`
        );
      } catch (err) {
        setFeedback({ tone: 'error', text: describeActionError(err) });
        void refreshStatus();
      } finally {
        busyRef.current = false;
        setBusy(null);
      }
    },
    [busy, refreshStatus, onToast]
  );

  const handleRedownload = useCallback(
    async (model: PrivacyDetectionManagedModel) => {
      if (busy || busyRef.current) return;
      busyRef.current = true;
      setBusy({ action: 'redownload', modelId: model.id });
      setFeedback({
        tone: 'info',
        text: `正在重新下载并校验“${model.name}”…`,
      });
      try {
        const result = await apiClient.redownloadPrivacyDetectionModel(model.id);
        await refreshStatus();
        setFeedback({
          tone: 'success',
          text:
            result.downloaded === false
              ? `模型“${model.name}”已通过校验，无需重新下载。`
              : `模型“${model.name}”已重新下载并校验成功。`,
        });
        onToast?.(`模型“${model.name}”已重新下载并校验`);
      } catch (err) {
        setFeedback({ tone: 'error', text: describeActionError(err) });
        void refreshStatus();
      } finally {
        busyRef.current = false;
        setBusy(null);
      }
    },
    [busy, refreshStatus, onToast]
  );

  const handleDelete = useCallback(
    async (model: PrivacyDetectionManagedModel) => {
      if (busy || busyRef.current) return;
      busyRef.current = true;
      setConfirmDeleteId(null);
      setBusy({ action: 'delete', modelId: model.id });
      setFeedback({
        tone: 'info',
        text: `正在删除本地模型“${model.name}”…`,
      });
      try {
        const result = await apiClient.deletePrivacyDetectionModel(model.id);
        await refreshStatus();
        setFeedback({
          tone: 'success',
          text: result.deleted
            ? `已删除本地模型“${model.name}”。`
            : `模型“${model.name}”已不存在。`,
        });
        onToast?.(
          result.deleted
            ? `已删除模型“${model.name}”`
            : `模型“${model.name}”已删除`
        );
      } catch (err) {
        setFeedback({ tone: 'error', text: describeActionError(err) });
        void refreshStatus();
      } finally {
        busyRef.current = false;
        setBusy(null);
      }
    },
    [busy, refreshStatus, onToast]
  );

  if (!open) return null;

  return (
    <div
      className="flow-modal-backdrop"
      onClick={() => {
        if (!busy) onClose();
      }}
    >
      <div
        className="flow-modal-card privacy-model-modal"
        role="dialog"
        aria-modal="true"
        aria-label="管理检测模型"
        aria-busy={busy ? true : undefined}
        onClick={(event) => event.stopPropagation()}
      >
        <div className="privacy-model-modal-head">
          <div className="privacy-model-modal-title">
            <MaterialIcon name="tune" size={20} style={{ color: '#a8c7fa' }} />
            <div>
              <h3>管理检测模型</h3>
              <p>
                按链接下载并校验本地权重；检测策略保持 seg 优先、bbox 回退。
              </p>
            </div>
          </div>
          <button
            type="button"
            className="privacy-icon-btn"
            onClick={onClose}
            disabled={Boolean(busy)}
            aria-label="关闭模型管理"
            title={busy ? '操作进行中，完成后可关闭' : '关闭'}
          >
            <MaterialIcon name="close" size={20} />
          </button>
        </div>

        <div className="privacy-model-modal-body">
          {feedback && (
            <div
              className={`privacy-alert ${feedback.tone}`}
              role={feedback.tone === 'error' ? 'alert' : 'status'}
            >
              {feedback.text}
            </div>
          )}
          {loadError && (
            <div className="privacy-alert error" role="alert">
              读取模型清单失败：{loadError}
              <button
                type="button"
                className="privacy-link-btn privacy-model-retry"
                onClick={() => void refreshStatus()}
              >
                重试
              </button>
            </div>
          )}

          <section className="privacy-model-summary" aria-label="当前生效模型">
            <div className="privacy-model-summary-item">
              <span className="privacy-model-summary-label">
                当前 seg 模型（优先）
              </span>
              <strong>
                {effectiveSeg
                  ? `${effectiveSeg.name}${
                      effectiveSeg.active ? ' · 已激活' : ' · 缓存扫描'
                    }`
                  : '未生效'}
              </strong>
              <span className="privacy-muted">
                {effectiveSeg?.available
                  ? '分割模型可用；无 polygon 或失败时逐图回退 bbox。'
                  : '没有可用的分割权重，检测将直接使用 bbox 回退。'}
              </span>
            </div>
            <div className="privacy-model-summary-item">
              <span className="privacy-model-summary-label">bbox 回退模型</span>
              <strong>
                {effectiveBbox.length
                  ? effectiveBbox
                      .map(
                        (model) =>
                          `${model.name}${model.available ? '' : '（缺失）'}`
                      )
                      .join('、')
                  : '无可用 bbox'}
              </strong>
              <span className="privacy-muted">
                {activeBboxCount > 0
                  ? `已显式激活 ${activeBboxCount} 个 bbox；仅运行已激活模型。`
                  : '未显式激活 bbox，默认使用内置回退模型。'}
              </span>
            </div>
          </section>

          <div className="privacy-model-modal-grid">
            <form
              className="privacy-model-download-card"
              onSubmit={(event) => void handleDownload(event)}
            >
              <div className="privacy-model-section-head">
                <div>
                  <h4>按链接下载</h4>
                  <span>仅支持 http/https，保存为 .pt 并校验后原子写入</span>
                </div>
              </div>
              <label className="privacy-field">
                <span>名称</span>
                <input
                  type="text"
                  value={name}
                  onChange={(event) => setName(event.target.value)}
                  placeholder="例如 my-seg-model"
                  autoComplete="off"
                  spellCheck={false}
                  disabled={Boolean(busy)}
                />
              </label>
              <label className="privacy-field">
                <span>模型链接（URL）</span>
                <input
                  type="text"
                  inputMode="url"
                  value={url}
                  onChange={(event) => setUrl(event.target.value)}
                  placeholder="https://example.com/model.pt"
                  autoComplete="off"
                  spellCheck={false}
                  disabled={Boolean(busy)}
                />
              </label>
              <div className="privacy-model-form-row">
                <label className="privacy-field">
                  <span>类型</span>
                  <FilterSelect
                    ariaLabel="选择模型类型"
                    value={kind}
                    onChange={(val) => setKind(val as PrivacyDetectionModelKind)}
                    disabled={Boolean(busy)}
                    options={[
                      { value: 'seg', label: 'seg · 实例分割（优先）' },
                      { value: 'bbox', label: 'bbox · 回退检测' },
                    ]}
                  />
                </label>
                <label className="privacy-field">
                  <span>SHA-256（可选）</span>
                  <input
                    type="text"
                    value={sha256}
                    onChange={(event) => setSha256(event.target.value)}
                    placeholder="64 位十六进制"
                    autoComplete="off"
                    spellCheck={false}
                    disabled={Boolean(busy)}
                  />
                </label>
              </div>
              <div className="privacy-model-download-actions">
                <button
                  type="submit"
                  className="editor-primary-pill"
                  disabled={Boolean(busy)}
                >
                  <MaterialIcon
                    name={
                      busy?.action === 'download'
                        ? 'progress_activity'
                        : 'download'
                    }
                    size={16}
                    className={busy?.action === 'download' ? 'spin' : undefined}
                  />
                  <span>
                    {busy?.action === 'download'
                      ? '下载并校验中…'
                      : '下载并校验'}
                  </span>
                </button>
                {busy?.action === 'download' && (
                  <span className="privacy-muted">
                    正在流式写入 .part，完成后原子发布
                  </span>
                )}
              </div>
              <div className="privacy-hint">
                不覆盖已有模型：相同来源且校验通过时跳过；不同来源或同名文件返回“模型已存在”。校验失败只清理临时文件，可修改后重试。
              </div>
            </form>

            <section
              className="privacy-model-list-card"
              aria-label="本地模型清单"
            >
              <div className="privacy-model-section-head">
                <div>
                  <h4>本地模型</h4>
                  <span>
                    {loading
                      ? '正在刷新清单…'
                      : `共 ${models.length} 个（内置与自定义）`}
                  </span>
                </div>
                <button
                  type="button"
                  className="privacy-link-btn"
                  onClick={() => void refreshStatus()}
                  disabled={loading || Boolean(busy)}
                >
                  <MaterialIcon name="refresh" size={15} />
                  <span>刷新</span>
                </button>
              </div>
              {!models.length ? (
                <div className="privacy-inline-empty">
                  {loading
                    ? '正在读取本地模型清单…'
                    : '暂无本地模型。可在左侧输入链接下载，或使用内置 bbox 回退模型。'}
                </div>
              ) : (
                <div className="privacy-model-list">
                  {models.map((model) => (
                    <ModelCard
                      key={model.id}
                      model={model}
                      busy={busy}
                      confirmDelete={confirmDeleteId === model.id}
                      onRequestDelete={() => setConfirmDeleteId(model.id)}
                      onCancelDelete={() => setConfirmDeleteId(null)}
                      onConfirmDelete={() => void handleDelete(model)}
                      onSetActive={(active) => void handleSetActive(model, active)}
                      onRedownload={() => void handleRedownload(model)}
                    />
                  ))}
                </div>
              )}
            </section>
          </div>

          <div className="privacy-model-modal-foot">
            <span>
              缓存目录：<code>{status?.cacheDir || '—'}</code>
            </span>
            {status?.registryPath && (
              <span>
                注册表：<code>{status.registryPath}</code>
              </span>
            )}
            {status?.device && <span>设备：{status.device}</span>}
          </div>
        </div>
      </div>
    </div>
  );
};
