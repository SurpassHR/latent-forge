import { useEffect, useMemo, useRef, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { Button, Field, Icon, Input, Modal, Select, useToast } from '@xmsthc/studio-ui';
import { useStudioSource } from '../app/DataSourceContext';
import { useDatasets, useSchemes } from '../api/hooks';
import { queryKeys } from '../app/query';
import type { DatasetConfigResult } from '../api/types';
import { collectSeriesOptions, SeriesField, seriesNameError } from './SeriesField';
import styles from './DatasetConfigModal.module.css';

type DatasetConfigTarget = {
  name: string;
  trigger?: string;
  scheme?: string;
  series?: string;
  type?: 't2i' | 'i2i';
  edit_instruction?: string;
  caption_mode?: string;
};

export function DatasetConfigModal({
  dataset,
  open,
  onClose,
  onSaved,
}: {
  dataset: DatasetConfigTarget | null;
  open: boolean;
  onClose: () => void;
  onSaved?: (result: DatasetConfigResult) => void;
}) {
  const source = useStudioSource();
  const schemesQuery = useSchemes();
  const datasetsQuery = useDatasets();
  const client = useQueryClient();
  const { pushToast } = useToast();
  const [name, setName] = useState('');
  const [trigger, setTrigger] = useState('');
  const [scheme, setScheme] = useState('');
  const [series, setSeries] = useState('');
  const [editInstruction, setEditInstruction] = useState('');
  const [captionMode, setCaptionMode] = useState('long');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const [initial, setInitial] = useState<DatasetConfigTarget | null>(null);
  const datasetRef = useRef(dataset);
  const targetName = dataset?.name;

  useEffect(() => {
    datasetRef.current = dataset;
  });

  // Initialise only for a newly opened modal or a different target dataset.
  // Background query refreshes may pass a new object for the same dataset, but
  // must not overwrite edits or validation state.
  useEffect(() => {
    if (!open) {
      setInitial(null);
      return;
    }
    const target = datasetRef.current;
    if (!target) {
      setInitial(null);
      return;
    }
    setName(target.name);
    setTrigger(target.trigger || '');
    setScheme(target.scheme || '');
    setSeries(target.series || '');
    setEditInstruction(target.edit_instruction || '');
    setCaptionMode(target.caption_mode || 'long');
    setInitial({
      name: target.name,
      trigger: target.trigger || '',
      scheme: target.scheme || '',
      series: target.series || '',
      type: target.type,
      edit_instruction: target.edit_instruction || '',
      caption_mode: target.caption_mode || 'long',
    });
    setError('');
  }, [open, targetName]);

  const save = async () => {
    if (!dataset || saving) return;
    const target = dataset;
    const nextName = name.trim();
    if (!nextName) {
      setError('数据集名不能为空');
      return;
    }
    const seriesError = seriesNameError(series);
    if (seriesError) {
      setError(seriesError);
      return;
    }
    setSaving(true);
    setError('');
    try {
      const result = await source.updateDatasetConfig(target.name, {
        name: nextName,
        trigger: trigger.trim(),
        scheme,
        series: series.trim(),
        ...(target.type === 'i2i' ? {
          edit_instruction: editInstruction.trim(),
          caption_mode: captionMode,
        } : {}),
      });
      await Promise.all([
        client.invalidateQueries({ queryKey: queryKeys.datasets }),
        client.invalidateQueries({ queryKey: queryKeys.dataset(target.name) }),
        client.invalidateQueries({ queryKey: queryKeys.dataset(result.name) }),
        client.invalidateQueries({ queryKey: queryKeys.jobs }),
        client.invalidateQueries({ queryKey: queryKeys.trainingQueue }),
        client.invalidateQueries({ queryKey: queryKeys.workflows }),
        client.invalidateQueries({ queryKey: queryKeys.fizgig }),
      ]);
      pushToast({
        message: result.renamed
          ? `数据集已改名为「${result.name}」${result.captions_updated ? `，${result.captions_updated} 个 caption 已更新` : ''}`
            + (result.series_changed ? `，系列已设为「${result.series || '未分组'}」` : '')
          : result.scheme_changed && !result.trigger_changed
          ? `训练 scheme 已更新为「${selectedScheme?.label || result.scheme || scheme}」，请重跑打标以应用新的 caption 策略`
          : result.trigger_changed
          ? `触发词已更新${result.captions_updated ? `，${result.captions_updated} 个 caption 已重写` : ''}`
          : result.series_changed
          ? (result.series ? `系列已更新为「${result.series}」` : '已清除系列分组')
          : target.type === 'i2i'
          ? 'i2i 配置已更新'
          : '数据集配置已更新',
        tone: 'success',
      });
      onSaved?.(result);
      onClose();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : '保存数据集配置失败');
    } finally {
      setSaving(false);
    }
  };

  const dirty = Boolean(dataset && initial) && (
    name.trim() !== (initial?.name || '')
    || trigger.trim() !== (initial?.trigger || '')
    || scheme !== (initial?.scheme || '')
    || series.trim() !== (initial?.series || '')
    || (dataset?.type === 'i2i' && (
      editInstruction.trim() !== (initial?.edit_instruction || '')
      || captionMode !== (initial?.caption_mode || 'long')
    ))
  );
  const selectedScheme = schemesQuery.data?.schemes.find((item) => item.id === scheme);
  const schemeChanged = Boolean(initial) && scheme !== (initial?.scheme || '');
  const seriesOptions = useMemo(
    () => collectSeriesOptions(datasetsQuery.data),
    [datasetsQuery.data],
  );
  const seriesIssue = seriesNameError(series);

  return (
    <Modal
      open={open}
      title="数据集配置"
      onClose={() => !saving && onClose()}
      footer={(
        <>
          <Button onClick={onClose} disabled={saving}>取消</Button>
          <Button variant="primary" icon="check" onClick={() => void save()} disabled={!dirty || saving || !name.trim() || Boolean(seriesIssue)}>
            {saving ? '保存中…' : '保存配置'}
          </Button>
        </>
      )}
    >
      <div className={styles.form}>
        <p className={styles.intro}>
          修改名称会同步移动数据集和原始采集目录；修改触发词会重写已完成数据集的 caption，
          并更新后续训练使用的默认采样 prompt。
        </p>
        {dataset && dataset.name !== name.trim() && name.trim() && (
          <div className={styles.notice}>
            <Icon name="warning" size={14} />
            <span>项目 URL、训练队列和历史工作流会切换到新名称；运行中的任务需要先完成或停止。</span>
          </div>
        )}
        <Field label="数据集名称" hint="字母、数字、下划线、连字符和中文">
          <Input value={name} onChange={(event) => setName(event.target.value)} placeholder="例如 miku_v1" />
        </Field>
        <Field label="类型" hint="创建时确定，之后只读">
          <Input readOnly value={dataset?.type === 'i2i' ? 'I2I · start/end 配对' : 'T2I · 文生图数据集'} />
        </Field>
        <Field label="触发词" hint={selectedScheme?.trigger_hint || '留空表示不使用触发词；会自动写入每条训练 caption 开头'}>
          <Input value={trigger} onChange={(event) => setTrigger(event.target.value)} placeholder="例如 aq_scream" />
        </Field>
        <Field
          label="训练 scheme"
          hint={selectedScheme?.trigger_hint || '决定 caption 省略什么、触发词是否有效、建议张数与步数'}
        >
          <Select value={scheme} onChange={(event) => setScheme(event.target.value)}>
            {(schemesQuery.data?.schemes ?? []).map((item) => (
              <option key={item.id} value={item.id}>{item.label}</option>
            ))}
          </Select>
        </Field>
        {selectedScheme && (
          <p className={styles.intro}>
            {selectedScheme.description} 建议 {selectedScheme.images.min}–{selectedScheme.images.max} 张，
            目标约 {selectedScheme.images.target} 张；起始 {selectedScheme.training.rank}/{selectedScheme.training.alpha}。
          </p>
        )}
        {schemeChanged && (
          <div className={styles.notice}>
            <Icon name="warning" size={14} />
            <span>scheme 只改变打标与自检策略，不会自动重写已有 caption；切换后请重跑打标。</span>
          </div>
        )}
        <SeriesField value={series} onChange={setSeries} options={seriesOptions} />
        {dataset?.type === 'i2i' && (
          <>
            <Field label="Edit 指令" hint="只用于 Fizgig 预览，不写入 caption">
              <Input value={editInstruction} onChange={(event) => setEditInstruction(event.target.value)} placeholder="例如 turn this into a photorealistic photo" />
            </Field>
            <Field label="Caption 模式" hint="两侧打标共用">
              <Select value={captionMode} onChange={(event) => setCaptionMode(event.target.value)}>
                <option value="long">自然语言 · long</option>
                <option value="casual">口语 · casual</option>
                <option value="booru">Booru 标签</option>
                <option value="sd">SD Prompt</option>
              </Select>
            </Field>
          </>
        )}
        {error && <p className={styles.error} role="alert">{error}</p>}
      </div>
    </Modal>
  );
}
