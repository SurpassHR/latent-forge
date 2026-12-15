import { useEffect, useMemo, useState } from 'react';
import { useParams } from 'react-router-dom';
import { useQueryClient } from '@tanstack/react-query';
import { useDatasets, useServerStatus, useWorkflow } from '../../api/hooks';
import { useStudioSource } from '../../app/DataSourceContext';
import { useWorkspaceNavigate } from '../../app/useWorkspaceNavigate';
import { workspaceStagePath } from '../../app/workspaceRoutes';
import { queryKeys } from '../../app/query';
import { AppShell } from '../../components/AppShell';
import { WorkflowGraph } from '../../components/WorkflowGraph';
import { Thumbnail } from '../../components/Thumbnail';
import { Icon } from '@xmsthc/studio-ui';
import { Badge, Button, EmptyState, Page, PageHeader } from '@xmsthc/studio-ui';
import { WorkbenchCommandBar as CommandBar } from '@xmsthc/studio-ui';
import { ConfirmDialog, Modal } from '@xmsthc/studio-ui';
import { useToast } from '@xmsthc/studio-ui';
import type { WorkflowStep, WorkflowStepKey, TrainingSample } from '../../api/types';
import {
  WORKFLOW_STATUS_LABEL, WORKFLOW_STEP_STATUS_LABEL,
  workflowCurrentStep, workflowProgress, workflowTone,
} from '../../lib/workflows';
import { formatDate, nextProjectStage } from '../../lib/project';
import styles from './WorkflowsPage.module.css';

const STEP_TONE: Record<string, 'default' | 'accent' | 'warn' | 'danger'> = {
  done: 'accent', running: 'accent', waiting: 'warn', failed: 'danger', pending: 'default', skipped: 'default',
};

export function WorkflowDetailPage() {
  const { id = '' } = useParams();
  const source = useStudioSource();
  const navigate = useWorkspaceNavigate();
  const client = useQueryClient();
  const workflowQuery = useWorkflow(id);
  const serverQuery = useServerStatus();
  const workflow = workflowQuery.data;
  const datasetsQuery = useDatasets();
  const { pushToast } = useToast();
  const [selectedKey, setSelectedKey] = useState<WorkflowStepKey | undefined>();
  const [stopOpen, setStopOpen] = useState(false);
  const [spendOpen, setSpendOpen] = useState(false);
  const [samplesOpen, setSamplesOpen] = useState(false);
  const [samples, setSamples] = useState<TrainingSample[]>([]);
  const [samplesLoading, setSamplesLoading] = useState(false);
  const [, setBusy] = useState(false);

  const current = workflow ? workflowCurrentStep(workflow) : undefined;
  const selected = useMemo(
    () => workflow?.steps.find((step) => step.key === selectedKey) ?? current,
    [current, selectedKey, workflow?.steps],
  );
  const selectedNode = useMemo(
    () => workflow?.nodes?.find((node) => node.key === selected?.key),
    [selected?.key, workflow?.nodes],
  );
  const currentNode = selectedNode ?? workflow?.nodes?.find((node) => node.key === current?.key);

  useEffect(() => {
    setSelectedKey(undefined);
  }, [id]);

  useEffect(() => {
    if (!workflow) return;
    setSelectedKey((key) => key || (workflow.current_step === 'done' ? workflow.steps.at(-1)?.key : workflow.current_step));
  }, [workflow]);

  const updateLocal = (next: typeof workflow) => {
    if (!next) return;
    client.setQueryData(queryKeys.workflow(id), next);
    void client.invalidateQueries({ queryKey: queryKeys.workflows });
  };

  const act = async (message: string, action: () => Promise<typeof workflow>) => {
    setBusy(true);
    try {
      const next = await action();
      updateLocal(next);
      pushToast({ message, tone: 'success' });
    } catch (error) {
      pushToast({ message: error instanceof Error ? error.message : '工作流操作失败', tone: 'danger' });
    } finally {
      setBusy(false);
    }
  };

  const openSamples = async () => {
    const testId = workflow?.queue.test;
    if (!testId) {
      pushToast({ message: '工作流还没有测试训练任务', tone: 'danger' });
      return;
    }
    setSamplesOpen(true);
    setSamplesLoading(true);
    try {
      const payload = await source.getTrainingSamples(testId);
      setSamples(payload.items);
    } catch (error) {
      pushToast({ message: error instanceof Error ? error.message : '无法读取测试样例', tone: 'danger' });
    } finally {
      setSamplesLoading(false);
    }
  };

  const approveTest = async () => {
    if (!workflow) return;
    setSamplesOpen(false);
    await act('测试已通过，正式训练已安排', () => source.approveWorkflowTest(workflow.id, {
      epochs: Number(workflow.config.formal_epochs) || undefined,
      megapixels: String(workflow.config.formal_megapixels || ''),
    }));
  };

  const review = () => navigate(`/project/${encodeURIComponent(workflow?.name || '')}/curate`);
  const training = () => navigate('/train');
  const project = () => {
    const summary = datasetsQuery.data?.find((item) => item.name === workflow?.name);
    navigate(`/project/${encodeURIComponent(workflow?.name || '')}/${summary ? nextProjectStage(summary) : 'curate'}`);
  };
  const releaseResources = async () => {
    if (!workflow) return;
    await act('已请求停止 Modal', async () => {
      await source.stopModalRuntime();
      return source.resumeWorkflow(workflow.id);
    });
  };
  const approveGate = async (nodeId: string) => {
    if (!workflow) return;
    await act('人工门禁已批准，节点继续执行', () => source.releaseWorkflowGate(workflow.id, nodeId));
  };
  const retryNode = async (nodeId: string) => {
    if (!workflow) return;
    await act('节点已重新排队', () => source.retryWorkflowNode(workflow.id, nodeId));
  };

  if (workflowQuery.isLoading) {
    return <AppShell activeStage="workflows" serverOnline={Boolean(serverQuery.data?.running)} onNavigate={() => undefined} inspectorTitle="工作流" inspector={<div className={styles.loading}>正在读取工作流…</div>}><div className={styles.loading}>正在读取工作流…</div></AppShell>;
  }
  if (workflowQuery.isError || !workflow) {
    return (
      <AppShell activeStage="workflows" serverOnline={Boolean(serverQuery.data?.running)} onNavigate={() => undefined} inspectorTitle="工作流" inspector={<div />}>
        <Page>
          <EmptyState icon="warning" title="无法读取工作流" action={<Button onClick={() => workflowQuery.refetch()}>重试</Button>}>
            {workflowQuery.error instanceof Error ? workflowQuery.error.message : '工作流可能已被删除。'}
          </EmptyState>
        </Page>
      </AppShell>
    );
  }

  const testId = workflow.queue.test;
  const action = selected?.action;
  const inspector = (
    <div className={styles.inspector}>
      <section className={styles.section}>
        <div className={styles.stepInspectorHead}>
          <div><span className={styles.label}>CURRENT STEP</span><h3>{selected?.label || '流程完成'}</h3></div>
          {selected && <Badge tone={STEP_TONE[selected.status]} dot>{WORKFLOW_STEP_STATUS_LABEL[selected.status]}</Badge>}
        </div>
        <p>{selected?.detail || '所有节点均已完成。'}</p>
        <div className={styles.stepActions}>
          {action === 'review' && <Button size="sm" variant="accent" icon="curate" onClick={review}>前往审核</Button>}
          {action === 'spend' && <Button size="sm" variant="accent" icon="play" onClick={() => setSpendOpen(true)}>授权启动 GPU</Button>}
          {action === 'test_approval' && <Button size="sm" variant="accent" icon="zoom" onClick={() => void openSamples()}>查看样例并确认</Button>}
          {selectedNode?.status === 'waiting' && selectedNode.gate && (
            <Button size="sm" variant="accent" icon="check" onClick={() => void approveGate(selectedNode.id)}>批准门禁并继续</Button>
          )}
          {selectedNode?.status === 'failed' && (
            <Button size="sm" icon="refresh" onClick={() => void retryNode(selectedNode.id)}>重试节点</Button>
          )}
          {action === 'retry' && <Button size="sm" icon="refresh" onClick={() => void act('已重试失败步骤', () => source.retryWorkflow(workflow.id))}>重试</Button>}
          {action === 'release' && <Button size="sm" variant="danger" icon="close" onClick={() => void releaseResources()}>停止并释放</Button>}
          {(selected?.key === 'test_train' || selected?.key === 'test_approval' || selected?.key === 'formal_train') && <Button size="sm" icon="list" onClick={training}>训练队列</Button>}
        </div>
      </section>
      {selectedNode && (
        <section className={styles.section}>
          <span className={styles.label}>NODE AGENT</span>
          <div className={styles.stepInspectorHead}>
            <div><h3>{selectedNode.title}</h3><code>{selectedNode.role} · {selectedNode.id}</code></div>
            <Badge tone={STEP_TONE[selectedNode.status] || 'default'}>{selectedNode.agent.status || selectedNode.status}</Badge>
          </div>
          <div className={styles.configGrid}>
            <span>依赖</span><strong>{selectedNode.depends_on.join(', ') || '无'}</strong>
            <span>尝试</span><strong>{selectedNode.attempts}</strong>
            <span>门禁</span><strong>{selectedNode.gate || selectedNode.gate_approved || '无'}</strong>
            <span>结果</span><strong>{String(selectedNode.result?.summary || selectedNode.error || '等待中')}</strong>
          </div>
          {selectedNode.agent_messages.length > 0 && (
            <details>
              <summary>子代理记录 · {selectedNode.agent_messages.length} 条</summary>
              <div className={styles.events}>
                {selectedNode.agent_messages.slice(-24).map((message, index) => (
                  <div key={`${message.ts}-${index}`} data-level={message.role === 'error' ? 'error' : undefined}>
                    <span>{message.role}</span>
                    {message.tool
                      ? `${message.tool} · ${message.status || ''} ${message.preview || ''}`
                      : message.text}
                  </div>
                ))}
              </div>
            </details>
          )}
        </section>
      )}
      <section className={styles.section}>
        <span className={styles.label}>流程参数</span>
        <div className={styles.configGrid}>
          <span>数据集</span><strong>{workflow.name}</strong>
          <span>模式</span><strong>{workflow.mode === 'collect' ? '新采集' : '已有数据集'}</strong>
          <span>系列</span><strong>{String(workflow.config.family || '—')}</strong>
          <span>测试</span><strong>{String(workflow.config.test_epochs || 2)} ep · {String(workflow.config.test_megapixels || '0.25')} MP</strong>
          <span>正式</span><strong>{String(workflow.config.formal_epochs || 12)} ep · {String(workflow.config.formal_megapixels || '1.0')} MP</strong>
          <span>创建</span><strong>{formatDate(workflow.created)}</strong>
        </div>
      </section>
      <section className={styles.section}>
        <span className={styles.label}>产物</span>
        {workflow.artifacts.length ? workflow.artifacts.map((artifact) => (
          <a className={styles.artifact} key={artifact.path} href={artifact.url} download={artifact.name}>
            <span>{artifact.name}</span><small>{Math.round(artifact.size / (1 << 20))} MB</small>
          </a>
        )) : <p>正式训练完成后会自动拉回本机。</p>}
      </section>
      <section className={styles.section}>
        <span className={styles.label}>最近事件</span>
        <div className={styles.events}>
          {[...workflow.events].reverse().slice(0, 14).map((event, index) => (
            <div key={`${event.ts}-${index}`} data-level={event.level}>
              <span>{event.step || 'workflow'}</span>{event.message}
            </div>
          ))}
          {!workflow.events.length && <p>暂无事件。</p>}
        </div>
      </section>
    </div>
  );

  return (
    <>
      <AppShell
        activeStage="workflows"
        projectName={workflow.name}
        projectSubtitle={WORKFLOW_STATUS_LABEL[workflow.status]}
        serverOnline={Boolean(serverQuery.data?.running)}
        statusText={current?.detail || WORKFLOW_STATUS_LABEL[workflow.status]}
        navState={{ workflows: { status: workflow.status.startsWith('waiting_') ? 'attention' : 'active' } }}
        onNavigate={(stage) => navigate(workspaceStagePath(stage))}
        datasets={datasetsQuery.data ?? []}
        inspectorTitle="步骤检查器"
        inspectorEyebrow="WORKFLOW"
        inspector={inspector}
        commandBar={
          <CommandBar
            left={<span className={styles.barMeta}>{workflow.name} · {workflow.mode === 'collect' ? '新采集' : '已有数据集'}</span>}
            center={<span>{current?.label || '已完成'} · {current?.detail || WORKFLOW_STATUS_LABEL[workflow.status]}</span>}
            progress={workflowProgress(workflow)}
            actions={<>
              <Button icon="refresh" onClick={() => void client.invalidateQueries({ queryKey: queryKeys.workflow(workflow.id) })}>刷新</Button>
              <Button icon="library" onClick={project}>数据集</Button>
              {workflow.status === 'waiting_review' && <Button variant="accent" icon="curate" onClick={review}>去审核</Button>}
              {workflow.status === 'waiting_spend' && <Button variant="accent" icon="play" onClick={() => setSpendOpen(true)}>授权启动 GPU</Button>}
              {workflow.status === 'waiting_test_approval' && (
                workflow.nodes?.length && currentNode
                  ? <Button variant="accent" icon="check" onClick={() => void approveGate(currentNode.id)}>批准测试门禁</Button>
                  : <Button variant="accent" icon="check" onClick={() => void openSamples()}>确认测试</Button>
              )}
              {workflow.status === 'waiting_human' && currentNode && (
                <Button variant="accent" icon="check" onClick={() => void approveGate(currentNode.id)}>批准门禁</Button>
              )}
              {workflow.status === 'waiting_release' && <Button variant="danger" icon="close" onClick={() => void releaseResources()}>停止并释放</Button>}
              {workflow.status === 'failed' && <Button icon="refresh" onClick={() => void act('已重试失败步骤', () => source.retryWorkflow(workflow.id))}>重试</Button>}
              {['running', 'waiting_review', 'waiting_spend', 'waiting_test_approval', 'waiting_release', 'waiting_human'].includes(workflow.status) && <Button variant="quiet" icon="close" onClick={() => setStopOpen(true)}>停止流程</Button>}
            </>}
          />
        }
      >
        <Page>
          <PageHeader
            kicker={`AGENT WORKFLOW · ${workflow.id}`}
            title={workflow.name}
            description={current?.detail || '流程已完成，可以在检查器中查看产物与事件。'}
            actions={
              <div className={styles.detailStatus}>
              <Badge tone={workflowTone(workflow.status)} dot>{WORKFLOW_STATUS_LABEL[workflow.status]}</Badge>
              <span>{formatDate(workflow.updated)}</span>
              </div>
            }
          />
          {workflow.error && <p className={styles.errorBanner}>{workflow.error}</p>}
          <div className={styles.graphPanel}>
            <div className={styles.graphHead}><span className={styles.label}>END-TO-END FLOW</span><span>{Math.round(workflowProgress(workflow) * 100)}%</span></div>
            <WorkflowGraph workflow={workflow} selected={selected?.key} onSelect={(step: WorkflowStep) => setSelectedKey(step.key)} />
          </div>
          <div className={styles.modeNotice}>
            <Icon name="warning" size={14} />
            <span><strong>人工门禁：</strong>审核/裁剪和测试样例确认只能由你完成；Agent 不能 approve 审核或自动跳过确认。</span>
          </div>
        </Page>
      </AppShell>

      <ConfirmDialog
        open={stopOpen}
        title="停止这个工作流？"
        message="会停止该流程的活动训练、释放 workflow hold，并在 Modal 由本流程启动时停止 GPU。已下载图片和 LoRA 产物不会删除。"
        confirmLabel="停止流程"
        dangerous
        onClose={() => setStopOpen(false)}
        onConfirm={() => { setStopOpen(false); void act('工作流已停止', () => source.cancelWorkflow(workflow.id)); }}
      />

      <ConfirmDialog
        open={spendOpen}
        title="授权启动付费 GPU？"
        message="确认后工作流会部署 Modal、启动 Fizgig 并开始按 GPU 时长计费。训练产物归档后会自动释放。"
        confirmLabel="授权并启动"
        onClose={() => setSpendOpen(false)}
        onConfirm={() => { setSpendOpen(false); void act('已授权启动 GPU', () => source.resumeWorkflow(workflow.id, true)); }}
      />

      <Modal
        open={samplesOpen}
        wide
        title={`${workflow.name} · 测试样例`}
        onClose={() => setSamplesOpen(false)}
        footer={<>
          <Button onClick={() => setSamplesOpen(false)}>稍后确认</Button>
          <Button variant="accent" icon="check" onClick={() => void approveTest()} disabled={samplesLoading || !testId}>通过测试，安排正式训练</Button>
        </>}
      >
        {samplesLoading ? <div className={styles.loading}>正在读取 Fizgig 样例…</div> : samples.length ? (
          <div className={styles.sampleGrid}>
            {samples.map((sample) => (
              <figure key={sample.path}>
                <Thumbnail
                  src={source.trainingSampleUrl(testId || '', sample.path)}
                  copySrc={source.trainingSampleUrl(testId || '', sample.path)}
                  alt={sample.name}
                  fit="contain"
                />
                <figcaption>epoch {sample.epoch ?? '—'} · {sample.prompt || sample.name}</figcaption>
              </figure>
            ))}
          </div>
        ) : <p className={styles.emptySamples}>这个测试还没有生成样例。</p>}
      </Modal>
    </>
  );
}
