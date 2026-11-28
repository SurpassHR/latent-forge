import { useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { Button, ConfirmDialog, useToast } from '@xmsthc/studio-ui';
import { useFizgig, useModalRuntime, useTrainingQueue } from '../api/hooks';
import { useStudioSource } from '../app/DataSourceContext';
import { queryKeys } from '../app/query';
import type { ModalRuntimeInput } from '../api/types';
import { FizgigConnectCard } from './FizgigConnectCard';
import { ModalRuntimeCard } from './ModalRuntimeCard';
import { ModalRuntimeModal } from './ModalRuntimeModal';
import styles from './TrainingBackendPanel.module.css';

export function TrainingBackendPanel() {
  const source = useStudioSource();
  const client = useQueryClient();
  const { pushToast } = useToast();
  const fizgig = useFizgig().data;
  const runtime = useModalRuntime().data;
  const queue = useTrainingQueue().data;
  const [runtimeOpen, setRuntimeOpen] = useState(false);
  const [stopOpen, setStopOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const active = queue?.active ?? null;

  const refresh = async () => {
    await Promise.all([
      client.invalidateQueries({ queryKey: queryKeys.fizgig }),
      client.invalidateQueries({ queryKey: queryKeys.modalRuntime }),
      client.invalidateQueries({ queryKey: queryKeys.trainingQueue }),
    ]);
  };

  const saveRuntime = async (input: ModalRuntimeInput) => {
    const state = await source.saveModalRuntime(input);
    client.setQueryData(queryKeys.modalRuntime, state);
    await client.invalidateQueries({ queryKey: queryKeys.fizgig });
    pushToast({
      message: state.configured ? 'Modal 启动配置已保存' : '配置已保存，但启动路径尚未通过检查',
      tone: state.configured ? 'success' : 'danger',
    });
    return state;
  };

  const startRuntime = async () => {
    setBusy(true);
    try {
      const state = await source.startModalRuntime();
      client.setQueryData(queryKeys.modalRuntime, state);
      pushToast({ message: 'Modal 部署已开始；Fizgig 就绪后即可训练', tone: 'success' });
    } catch (error) {
      pushToast({ message: error instanceof Error ? error.message : '无法启动 Modal', tone: 'danger' });
    } finally {
      setBusy(false);
    }
  };

  const stopRuntime = async () => {
    setStopOpen(false);
    setBusy(true);
    try {
      const state = await source.stopModalRuntime();
      client.setQueryData(queryKeys.modalRuntime, state);
      pushToast({ message: '已停止 Modal，GPU 资源正在释放', tone: 'success' });
      await refresh();
    } catch (error) {
      pushToast({ message: error instanceof Error ? error.message : '停止 Modal 失败', tone: 'danger' });
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className={styles.body}>
      <header className={styles.hero}>
        <span>TRAINING BACKEND</span>
        <h3>Fizgig 与 Modal</h3>
        <p>后端连接和 GPU 启动方式是全局设置，所有数据集与训练队列共用。</p>
      </header>

      <FizgigConnectCard
        fizgig={fizgig}
        runtime={runtime}
        onConfigureModal={() => setRuntimeOpen(true)}
        onStartModal={() => void startRuntime()}
      />

      <section className={styles.modalSection}>
        <div className={styles.sectionHead}>
          <div><span>MODAL</span><strong>可选的 GPU 启动方式</strong></div>
          <Button size="sm" icon="settings" onClick={() => setRuntimeOpen(true)}>启动配置</Button>
        </div>
        <ModalRuntimeCard
          status={runtime}
          busy={busy}
          onConfigure={() => setRuntimeOpen(true)}
          onStart={() => void startRuntime()}
          onStop={() => setStopOpen(true)}
        />
      </section>

      <ModalRuntimeModal
        open={runtimeOpen}
        initial={runtime}
        onClose={() => setRuntimeOpen(false)}
        onSave={saveRuntime}
      />

      <ConfirmDialog
        open={stopOpen}
        title="停止 Modal 并释放 GPU？"
        message={active
          ? `队列中的「${active.name}」还在训练。停止 Modal 会中断当前训练；已提交到 Volume 的 epoch 会保留。`
          : '停止后 Fizgig 和 Modal GPU 容器会退出，模型、数据集和训练产物仍保留在 Volume。'}
        confirmLabel="停止并释放"
        dangerous
        onClose={() => setStopOpen(false)}
        onConfirm={() => void stopRuntime()}
      />
    </div>
  );
}
