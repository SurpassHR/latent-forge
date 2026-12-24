import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { apiClient } from '../services/apiClient';
import type { MediaAsset, PromptTemplate, PromptTemplateInput } from '../types/flow';
import { MaterialIcon } from './MaterialIcon';

const MODEL_SUGGESTIONS = [
  'Flux.1 Dev',
  'SDXL 1.0',
  'Krea 2',
  'Qwen Image 2.1',
  'MOSS-Image',
  'MiniMax H3 Image',
  'Klein 9B',
  'Flux 3 Image Klein',
];
const MAX_IMAGE_BYTES = 20 * 1024 * 1024;

interface PromptDraft {
  name: string;
  description: string;
  prompt: string;
  model: string;
}

const EMPTY_DRAFT: PromptDraft = {
  name: '',
  description: '',
  prompt: '',
  model: '',
};

function draftFromTemplate(template: PromptTemplate): PromptDraft {
  return {
    name: template.name,
    description: template.description || '',
    prompt: template.prompt || '',
    model: template.model || '',
  };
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
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(
    d.getDate()
  ).padStart(2, '0')} 更新`;
}

interface PromptTemplatesViewProps {
  assets: MediaAsset[];
  onToast: (msg: string) => void;
}

export const PromptTemplatesView: React.FC<PromptTemplatesViewProps> = ({
  assets,
  onToast,
}) => {
  const [templates, setTemplates] = useState<PromptTemplate[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [query, setQuery] = useState('');

  const [editorOpen, setEditorOpen] = useState(false);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [existingTemplate, setExistingTemplate] = useState<PromptTemplate | null>(null);
  const [draft, setDraft] = useState<PromptDraft>(EMPTY_DRAFT);
  const [pendingImage, setPendingImage] = useState<File | null>(null);
  const [pendingPreviewUrl, setPendingPreviewUrl] = useState('');
  const [removeExistingImage, setRemoveExistingImage] = useState(false);
  const [assetPickBusy, setAssetPickBusy] = useState(false);
  const [uiError, setUiError] = useState('');
  const [saving, setSaving] = useState(false);

  const [deleting, setDeleting] = useState<PromptTemplate | null>(null);
  const [deleteBusy, setDeleteBusy] = useState(false);
  const [duplicatingId, setDuplicatingId] = useState<string | null>(null);

  const imageAssets = useMemo(
    () => assets.filter((asset) => !asset.trashed && asset.kind === 'image'),
    [assets]
  );

  const loadTemplates = useCallback(async (showSpinner = true) => {
    if (showSpinner) setLoading(true);
    setError('');
    try {
      const res = await apiClient.listPromptTemplates();
      setTemplates(Array.isArray(res.templates) ? res.templates : []);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      if (showSpinner) setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadTemplates();
  }, [loadTemplates]);

  useEffect(() => {
    if (!pendingImage) {
      setPendingPreviewUrl('');
      return;
    }
    const url = URL.createObjectURL(pendingImage);
    setPendingPreviewUrl(url);
    return () => URL.revokeObjectURL(url);
  }, [pendingImage]);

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

  const visibleTemplates = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return templates;
    return templates.filter((t) =>
      [t.name, t.description, t.prompt, t.model]
        .filter(Boolean)
        .some((text) => String(text).toLowerCase().includes(q))
    );
  }, [templates, query]);

  const patchDraft = <K extends keyof PromptDraft>(key: K, value: PromptDraft[K]) => {
    setDraft((prev) => ({ ...prev, [key]: value }));
    setUiError('');
  };

  const resetEditorTransient = () => {
    setPendingImage(null);
    setPendingPreviewUrl('');
    setRemoveExistingImage(false);
    setAssetPickBusy(false);
    setUiError('');
  };

  const openCreate = () => {
    setEditingId(null);
    setExistingTemplate(null);
    setDraft(EMPTY_DRAFT);
    resetEditorTransient();
    setEditorOpen(true);
  };

  const openEdit = (template: PromptTemplate) => {
    setEditingId(template.id);
    setExistingTemplate(template);
    setDraft(draftFromTemplate(template));
    resetEditorTransient();
    setEditorOpen(true);
  };

  const setImageFile = (file: File) => {
    if (!file.type.startsWith('image/')) {
      const msg = '示例图必须是图片文件';
      setUiError(msg);
      onToast(msg);
      return;
    }
    if (file.size > MAX_IMAGE_BYTES) {
      const msg = '示例图不能超过 20MB';
      setUiError(msg);
      onToast(msg);
      return;
    }
    setPendingImage(file);
    setRemoveExistingImage(false);
    setUiError('');
  };

  const handlePickAsset = async (assetId: string) => {
    if (!assetId || assetPickBusy) return;
    const asset = imageAssets.find((item) => item.id === assetId);
    if (!asset) return;
    setAssetPickBusy(true);
    try {
      const { blob, contentType } = await apiClient.fetchAssetBlob(asset.id, 'current');
      const ext = (contentType.split('/')[1] || 'png').replace(/[^a-z0-9]/gi, '') || 'png';
      setImageFile(new File([blob], `${asset.id}.${ext}`, { type: contentType || 'image/png' }));
    } catch (err) {
      const msg = `读取素材示例图失败：${err instanceof Error ? err.message : String(err)}`;
      setUiError(msg);
      onToast(msg);
    } finally {
      setAssetPickBusy(false);
    }
  };

  const handleSave = async () => {
    if (saving) return;
    const name = draft.name.trim();
    const prompt = draft.prompt.trim();
    if (!name) {
      const msg = '模板名称不能为空';
      setUiError(msg);
      onToast(msg);
      return;
    }
    if (!prompt) {
      const msg = '提示词内容不能为空';
      setUiError(msg);
      onToast(msg);
      return;
    }
    const payload: PromptTemplateInput = {
      name,
      description: draft.description.trim(),
      prompt,
      model: draft.model.trim(),
    };
    setSaving(true);
    let savedId = editingId;
    try {
      let saved: PromptTemplate;
      if (editingId) {
        saved = await apiClient.updatePromptTemplate(editingId, payload);
      } else {
        saved = await apiClient.createPromptTemplate(payload);
      }
      savedId = saved.id;
      if (pendingImage) {
        saved = await apiClient.uploadPromptTemplateImage(saved.id, pendingImage, pendingImage.name);
      } else if (removeExistingImage && saved.hasExampleImage) {
        saved = await apiClient.deletePromptTemplateImage(saved.id);
      }
      setTemplates((prev) =>
        [saved, ...prev.filter((item) => item.id !== saved.id)].sort(
          (a, b) => b.updatedAt - a.updatedAt
        )
      );
      onToast(editingId ? `已更新提示词模板「${saved.name}」` : `已新建提示词模板「${saved.name}」`);
      setEditorOpen(false);
      setEditingId(null);
      setExistingTemplate(null);
    } catch (err) {
      const msg = `保存提示词模板失败：${err instanceof Error ? err.message : String(err)}`;
      setUiError(msg);
      onToast(msg);
      if (savedId) {
        // The template record may already exist; continue editing it on retry.
        setEditingId(savedId);
        void loadTemplates(false);
      }
    } finally {
      setSaving(false);
    }
  };

  const handleDuplicate = async (template: PromptTemplate) => {
    if (duplicatingId) return;
    setDuplicatingId(template.id);
    try {
      let created = await apiClient.createPromptTemplate({
        name: `${template.name} 副本`,
        description: template.description,
        prompt: template.prompt,
        model: template.model,
      });
      if (template.hasExampleImage && template.exampleImageUrl) {
        try {
          const resp = await fetch(template.exampleImageUrl);
          if (resp.ok) {
            const blob = await resp.blob();
            created = await apiClient.uploadPromptTemplateImage(
              created.id,
              new File([blob], 'example.png', { type: blob.type || 'image/png' }),
              'example.png'
            );
          }
        } catch {
          // The copy is still useful without an example image.
        }
      }
      setTemplates((prev) =>
        [created, ...prev].sort((a, b) => b.updatedAt - a.updatedAt)
      );
      onToast(`已复制提示词模板「${created.name}」`);
    } catch (err) {
      onToast(`复制提示词模板失败：${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setDuplicatingId(null);
    }
  };

  const handleDelete = async () => {
    if (!deleting || deleteBusy) return;
    setDeleteBusy(true);
    try {
      await apiClient.deletePromptTemplate(deleting.id);
      setTemplates((prev) => prev.filter((item) => item.id !== deleting.id));
      onToast(`已删除提示词模板「${deleting.name}」`);
      setDeleting(null);
    } catch (err) {
      onToast(`删除提示词模板失败：${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setDeleteBusy(false);
    }
  };

  const handleCopyPrompt = async (template: PromptTemplate) => {
    try {
      await navigator.clipboard.writeText(template.prompt);
      onToast(`已复制「${template.name}」的提示词`);
    } catch {
      onToast('复制失败，请手动选择提示词文本');
    }
  };

  const existingImageUrl =
    existingTemplate?.hasExampleImage && !removeExistingImage
      ? existingTemplate.exampleImageUrl
      : '';
  const previewSrc = pendingPreviewUrl || existingImageUrl;

  return (
    <div className="workspace-scroll training-templates-page prompt-templates-page" style={{ paddingBottom: 100 }}>
      <div className="templates-page-head">
        <div>
          <h2 className="templates-page-title">提示词模板</h2>
          <div className="templates-page-subtitle">
            保存常用提示词与对应的生成模型，并附上生成示例图；全局共享，方便随时复用与对照
          </div>
        </div>
        <div className="templates-page-actions">
          <button
            type="button"
            className="server-config-btn"
            onClick={() => void loadTemplates()}
            disabled={loading}
            title="刷新提示词模板列表"
          >
            <MaterialIcon name="refresh" size={15} />
            <span>{loading ? '加载中…' : '刷新'}</span>
          </button>
          <button type="button" className="editor-primary-pill" onClick={openCreate}>
            <MaterialIcon name="add" size={16} />
            <span>新建提示词模板</span>
          </button>
        </div>
      </div>

      <div className="templates-toolbar">
        <div className="home-search templates-search">
          <MaterialIcon name="search" size={17} style={{ color: 'rgba(255,255,255,0.55)' }} />
          <input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="搜索模板名称、提示词或生成模型…"
            aria-label="搜索提示词模板"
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
          <span>读取提示词模板失败：{error}</span>
          <button type="button" className="server-config-btn" onClick={() => void loadTemplates()}>
            重试
          </button>
        </div>
      )}

      {loading && templates.length === 0 ? (
        <div className="templates-empty">
          <MaterialIcon name="sync" size={30} className="templates-spin" />
          <div className="templates-empty-title">正在读取提示词模板…</div>
        </div>
      ) : visibleTemplates.length === 0 ? (
        <div className="templates-empty">
          <MaterialIcon name="edit_note" size={38} style={{ color: 'rgba(255,255,255,0.3)' }} />
          <div className="templates-empty-title">
            {templates.length === 0 ? '还没有提示词模板' : '没有匹配的提示词模板'}
          </div>
          <div className="templates-empty-sub">
            {templates.length === 0
              ? '新建一个提示词模板，记录提示词、生成模型与生成示例图，便于后续采样或复用。'
              : '换个关键词，或清除搜索查看全部模板。'}
          </div>
          {templates.length === 0 ? (
            <button type="button" className="editor-primary-pill" onClick={openCreate}>
              <MaterialIcon name="add" size={16} />
              <span>新建第一个提示词模板</span>
            </button>
          ) : (
            <button type="button" className="server-config-btn" onClick={() => setQuery('')}>
              清除搜索
            </button>
          )}
        </div>
      ) : (
        <div className="template-grid prompt-template-grid" role="list" aria-label="提示词模板列表">
          {visibleTemplates.map((template) => (
            <article key={template.id} className="template-card prompt-card" role="listitem">
              <div className="prompt-card-media">
                {template.hasExampleImage ? (
                  <img
                    src={template.exampleImageUrl}
                    alt={`${template.name} 示例图`}
                    loading="lazy"
                  />
                ) : (
                  <div className="prompt-card-media-empty">
                    <MaterialIcon name="image" size={26} />
                    <span>暂无示例图</span>
                  </div>
                )}
              </div>

              <div className="template-card-head">
                <div className="template-card-title-wrap">
                  <div className="template-card-name">{template.name}</div>
                  <div className="template-card-family prompt-card-model">
                    <MaterialIcon name="auto_awesome" size={12} />
                    <span>{template.model || '未指定生成模型'}</span>
                  </div>
                </div>
              </div>

              {template.description && (
                <p className="template-card-desc">{template.description}</p>
              )}

              <div className="prompt-card-prompt" title={template.prompt}>
                {template.prompt}
              </div>

              <div className="template-card-foot">
                <span className="template-updated">{formatUpdatedAt(template.updatedAt)}</span>
                <div className="template-card-actions">
                  <button
                    type="button"
                    className="mini-icon-btn"
                    title="复制提示词"
                    aria-label={`复制提示词 ${template.name}`}
                    onClick={() => void handleCopyPrompt(template)}
                  >
                    <MaterialIcon name="content_copy" size={16} />
                  </button>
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
                    <MaterialIcon name="content_paste" size={16} />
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
            </article>
          ))}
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
            className="flow-modal-card template-editor-modal prompt-editor-modal"
            role="dialog"
            aria-modal="true"
            aria-label={editingId ? '编辑提示词模板' : '新建提示词模板'}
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
                  {editingId ? '编辑提示词模板' : '新建提示词模板'}
                </span>
              </div>
              <button
                type="button"
                className="mini-icon-btn"
                onClick={() => setEditorOpen(false)}
                disabled={saving}
                aria-label="关闭提示词模板编辑器"
              >
                <MaterialIcon name="close" size={18} />
              </button>
            </div>

            <div className="template-editor-body">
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
                    placeholder="例如：人像特写 · 柔光"
                    onChange={(e) => patchDraft('name', e.target.value)}
                    autoFocus
                  />
                </label>
                <label className="template-field">
                  <span>生成模型</span>
                  <input
                    className="server-config-input"
                    value={draft.model}
                    maxLength={120}
                    list="prompt-model-suggestions"
                    placeholder="例如：Flux.1 Dev"
                    onChange={(e) => patchDraft('model', e.target.value)}
                  />
                </label>
              </div>
              <datalist id="prompt-model-suggestions">
                {MODEL_SUGGESTIONS.map((name) => (
                  <option key={name} value={name} />
                ))}
              </datalist>

              <label className="template-field">
                <span>说明（可选）</span>
                <input
                  className="server-config-input"
                  value={draft.description}
                  maxLength={300}
                  placeholder="这套提示词的适用场景或注意事项"
                  onChange={(e) => patchDraft('description', e.target.value)}
                />
              </label>

              <label className="template-field">
                <span>提示词</span>
                <textarea
                  className="server-config-input prompt-textarea"
                  value={draft.prompt}
                  maxLength={8000}
                  rows={6}
                  placeholder="填写提示词正文，例如：close-up portrait, soft rim light, 85mm lens"
                  onChange={(e) => patchDraft('prompt', e.target.value)}
                />
              </label>

              <div className="template-editor-section-title">生成示例图</div>
              <div className="prompt-example-row">
                <div className="prompt-example-preview">
                  {previewSrc ? (
                    <img src={previewSrc} alt="示例图预览" />
                  ) : (
                    <div className="prompt-card-media-empty">
                      <MaterialIcon name="image" size={26} />
                      <span>尚未添加示例图</span>
                    </div>
                  )}
                </div>
                <div className="prompt-example-controls">
                  <div className="prompt-example-actions">
                    <label className="server-config-btn prompt-upload-btn">
                      <MaterialIcon name="upload" size={15} />
                      <span>{pendingImage ? '更换本地图片' : '选择本地图片'}</span>
                      <input
                        type="file"
                        accept="image/*"
                        hidden
                        onChange={(e) => {
                          const file = e.target.files?.[0];
                          if (file) setImageFile(file);
                          e.target.value = '';
                        }}
                      />
                    </label>
                    {previewSrc && (
                      <button
                        type="button"
                        className="server-config-btn"
                        onClick={() => {
                          setPendingImage(null);
                          if (existingTemplate?.hasExampleImage) setRemoveExistingImage(true);
                        }}
                        disabled={saving}
                      >
                        <MaterialIcon name="close" size={15} />
                        <span>移除示例图</span>
                      </button>
                    )}
                  </div>
                  <label className="template-field">
                    <span>或从当前工作区素材库选择生成示例图</span>
                    <select
                      className="flow-select compact"
                      value=""
                      disabled={assetPickBusy || saving || imageAssets.length === 0}
                      onChange={(e) => {
                        const id = e.target.value;
                        e.target.value = '';
                        void handlePickAsset(id);
                      }}
                    >
                      <option value="">
                        {imageAssets.length === 0 ? '当前工作区暂无图像素材' : '选择一张图像素材…'}
                      </option>
                      {imageAssets.map((asset) => (
                        <option key={asset.id} value={asset.id}>
                          {asset.title}
                          {asset.model ? ` · ${asset.model}` : ''}
                        </option>
                      ))}
                    </select>
                  </label>
                  <div className="template-hint">
                    支持 JPG / PNG / WebP，单张不超过 20MB；示例图会随模板保存并在卡片中展示。
                  </div>
                </div>
              </div>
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
            aria-label="删除提示词模板"
            onClick={(e) => e.stopPropagation()}
          >
            <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
              <MaterialIcon name="delete" size={20} style={{ color: '#f28b82' }} />
              <span style={{ fontFamily: 'var(--font-display)', fontSize: 16, fontWeight: 500 }}>
                删除提示词模板
              </span>
            </div>
            <p style={{ margin: 0, fontSize: 13, lineHeight: 1.6, color: 'rgba(255,255,255,0.72)' }}>
              确认删除提示词模板「{deleting.name}」？对应的示例图也会一并移除。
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
