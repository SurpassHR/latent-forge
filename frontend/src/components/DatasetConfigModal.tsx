import { useEffect, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { Button, Field, Icon, Input, Modal, useToast } from '@xmsthc/studio-ui';
import { useStudioSource } from '../app/DataSourceContext';
import { queryKeys } from '../app/query';
import type { DatasetConfigResult } from '../api/types';
import styles from './DatasetConfigModal.module.css';

export function DatasetConfigModal({
  dataset,
  open,
  onClose,
  onSaved,
}: {
  dataset: { name: string; trigger?: string } | null;
  open: boolean;
  onClose: () => void;
  onSaved?: (result: DatasetConfigResult) => void;
}) {
  const source = useStudioSource();
  const client = useQueryClient();
  const { pushToast } = useToast();
  const [name, setName] = useState('');
  const [trigger, setTrigger] = useState('');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    if (!open || !dataset) return;
    setName(dataset.name);
    setTrigger(dataset.trigger || '');
    setError('');
  }, [dataset, open]);

  const save = async () => {
    if (!dataset || saving) return;
    const nextName = name.trim();
    if (!nextName) {
      setError('数据集名不能为空');
      return;
    }
    setSaving(true);
    setError('');
    try {
      const result = await source.updateDatasetConfig(dataset.name, {
        name: nextName,
        trigger: trigger.trim(),
      });
      await Promise.all([
        client.invalidateQueries({ queryKey: queryKeys.datasets }),
        client.invalidateQueries({ queryKey: queryKeys.dataset(dataset.name) }),
        client.invalidateQueries({ queryKey: queryKeys.dataset(result.name) }),
        client.invalidateQueries({ queryKey: queryKeys.jobs }),
        client.invalidateQueries({ queryKey: queryKeys.trainingQueue }),
        client.invalidateQueries({ queryKey: queryKeys.workflows }),
        client.invalidateQueries({ queryKey: queryKeys.fizgig }),
      ]);
      pushToast({
        message: result.renamed
          ? `数据集已改名为「${result.name}」${result.captions_updated ? `，${result.captions_updated} 个 caption 已更新` : ''}`
          : `触发词已更新${result.captions_updated ? `，${result.captions_updated} 个 caption 已重写` : ''}`,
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

  const dirty = Boolean(dataset) && (name.trim() !== dataset?.name || trigger.trim() !== (dataset?.trigger || ''));

  return (
    <Modal
      open={open}
      title="数据集配置"
      onClose={() => !saving && onClose()}
      footer={(
        <>
          <Button onClick={onClose} disabled={saving}>取消</Button>
          <Button variant="primary" icon="check" onClick={() => void save()} disabled={!dirty || saving || !name.trim()}>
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
        <Field label="触发词" hint="留空表示不使用触发词；会自动写入每条训练 caption 开头">
          <Input value={trigger} onChange={(event) => setTrigger(event.target.value)} placeholder="例如 aq_scream" />
        </Field>
        {error && <p className={styles.error} role="alert">{error}</p>}
      </div>
    </Modal>
  );
}
