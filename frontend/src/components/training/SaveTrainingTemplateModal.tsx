import React, { useEffect, useMemo, useState } from 'react';
import { apiClient } from '../../services/apiClient';
import type { TrainingJob, TrainingTemplate } from '../../types/flow';
import { MaterialIcon } from '../MaterialIcon';

interface SaveTrainingTemplateModalProps {
  job: TrainingJob | null;
  onClose: () => void;
  onSaved: (template: TrainingTemplate) => void;
  onToast: (msg: string) => void;
}

const MODE_LABELS: Record<string, string> = {
  auto: '自动',
  t2i: 'T2I',
  i2i: 'I2I',
};

function defaultTemplateName(job: TrainingJob): string {
  const base = job.loraName || job.datasetName || job.id;
  const parts = [base, job.family || '训练', `r${job.rank}`, `${job.epochs}e`];
  return parts.join(' · ').slice(0, 80);
}

function defaultTemplateDescription(job: TrainingJob): string {
  return `由训练任务 ${job.id}（${job.datasetName}）保存`.slice(0, 300);
}

export const SaveTrainingTemplateModal: React.FC<SaveTrainingTemplateModalProps> = ({
  job,
  onClose,
  onSaved,
  onToast,
}) => {
  const [name, setName] = useState('');
  const [description, setDescription] = useState('');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    if (!job) return;
    setName(defaultTemplateName(job));
    setDescription(defaultTemplateDescription(job));
    setError('');
    setSaving(false);
  }, [job]);

  useEffect(() => {
    if (!job) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape' || e.isComposing || e.keyCode === 229) return;
      if (saving) return;
      e.preventDefault();
      onClose();
    };
    window.addEventListener('keydown', onKey, true);
    return () => window.removeEventListener('keydown', onKey, true);
  }, [job, saving, onClose]);

  const summary = useMemo(() => {
    if (!job) return null;
    const cfg = job.sampleConfig;
    const overrides = cfg?.overrides || {};
    return {
      family: job.family || '—',
      mode: MODE_LABELS[job.trainMode] || job.trainMode,
      rank: job.rank,
      epochs: job.epochs,
      megapixels: job.megapixels || cfg?.megapixels || '1.0',
      lora: job.loraName || job.datasetName,
      targetLora: job.targetLora || '',
      server: job.serverName || job.serverId || '自动节点',
      preset: cfg?.preset || '',
      overrideCount: Object.keys(overrides).length,
      sampleAtFirst: Boolean(job.sampleAtFirst ?? cfg?.sampleAtFirst),
      sampleEvery: cfg?.everyNEpochs || 0,
      sampleMaxOutputs: cfg?.maxOutputs || 6,
      shutdownAfterTrain: Boolean(cfg?.shutdownAfterTrain),
    };
  }, [job]);

  if (!job || !summary) return null;

  const handleSave = async () => {
    if (saving) return;
    const cleanName = name.trim();
    if (!cleanName) {
      setError('请填写模板名称');
      return;
    }
    setSaving(true);
    setError('');
    try {
      const created = await apiClient.saveTrainingTemplateFromJob(job.id, {
        name: cleanName,
        description: description.trim(),
      });
      onSaved(created);
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      setError(msg);
      onToast(`保存训练模板失败：${msg}`);
    } finally {
      setSaving(false);
    }
  };

  return (
    <div
      className="flow-modal-backdrop flow-modal-backdrop--stacked"
      onClick={() => {
        if (!saving) onClose();
      }}
    >
      <div
        className="flow-modal-card save-template-modal"
        role="dialog"
        aria-modal="true"
        aria-label="保存为训练模板"
        onClick={(e) => e.stopPropagation()}
      >
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 10 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <MaterialIcon name="save" size={20} style={{ color: '#a8c7fa' }} />
            <span style={{ fontFamily: 'var(--font-display)', fontSize: 16, fontWeight: 500 }}>
              保存为训练模板
            </span>
          </div>
          <button
            type="button"
            className="mini-icon-btn"
            onClick={onClose}
            disabled={saving}
            aria-label="关闭保存模板弹窗"
          >
            <MaterialIcon name="close" size={18} />
          </button>
        </div>

        <div className="save-template-source">
          <div>
            <span>来源任务</span>
            <strong>{job.id}</strong>
          </div>
          <div>
            <span>训练集</span>
            <strong>{job.datasetName}</strong>
          </div>
        </div>

        <div className="save-template-grid">
          <div>
            <span>基座 / 模式</span>
            <strong>
              {summary.family} · {summary.mode}
            </strong>
          </div>
          <div>
            <span>Rank / Epochs / 分辨率</span>
            <strong>
              r{summary.rank} · {summary.epochs}e · {summary.megapixels} MP
            </strong>
          </div>
          <div>
            <span>LoRA 命名</span>
            <strong>
              {summary.lora}
              {summary.targetLora && summary.targetLora !== summary.lora
                ? `（仓库组 ${summary.targetLora}）`
                : ''}
            </strong>
          </div>
          <div>
            <span>节点</span>
            <strong>{summary.server}</strong>
          </div>
          <div>
            <span>采样 / 关机</span>
            <strong>
              {summary.sampleAtFirst ? '首轮采样' : '非首轮采样'}
              {summary.sampleEvery > 0 ? ` · 每 ${summary.sampleEvery}e` : ''}
              {' · '}上限 {summary.sampleMaxOutputs} 张
              {summary.shutdownAfterTrain ? ' · 训后关机' : ''}
            </strong>
          </div>
          <div>
            <span>预设 / 高级参数</span>
            <strong>
              {summary.preset ? summary.preset : '远端默认预设'}
              {summary.overrideCount > 0 ? ` · ${summary.overrideCount} 项覆盖` : ' · 无覆盖'}
            </strong>
          </div>
        </div>

        <label className="template-field">
          <span>模板名称</span>
          <input
            className="server-config-input"
            value={name}
            maxLength={80}
            placeholder="输入训练模板名称"
            onChange={(e) => setName(e.target.value)}
            disabled={saving}
            autoFocus
          />
        </label>

        <label className="template-field">
          <span>说明（可选）</span>
          <input
            className="server-config-input"
            value={description}
            maxLength={300}
            placeholder="方便以后识别这套配方"
            onChange={(e) => setDescription(e.target.value)}
            disabled={saving}
          />
        </label>

        {error && (
          <div className="save-template-error" role="alert">
            <MaterialIcon name="error_outline" size={15} />
            <span>{error}</span>
          </div>
        )}

        <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
          <button
            type="button"
            className="server-config-btn"
            onClick={onClose}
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
            <span>{saving ? '保存中…' : '保存为模板'}</span>
          </button>
        </div>
      </div>
    </div>
  );
};
