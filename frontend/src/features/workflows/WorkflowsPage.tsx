import { useMemo } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { useDatasets, useServerStatus, useWorkflows } from '../../api/hooks';
import { useWorkspaceNavigate } from '../../app/useWorkspaceNavigate';
import { queryKeys } from '../../app/query';
import { AppShell } from '../../components/AppShell';
import { Badge, Button, EmptyState, Progress } from '../../components/ui';
import { CommandBar } from '../../components/CommandBar';
import { useAgentStore } from '../../store/agent';
import { formatDate, nextProjectStage } from '../../lib/project';
import {
  WORKFLOW_STATUS_LABEL, workflowCurrentStep, workflowProgress, workflowTone,
} from '../../lib/workflows';
import styles from './WorkflowsPage.module.css';

export function WorkflowsPage() {
  const navigate = useWorkspaceNavigate();
  const client = useQueryClient();
  const workflowsQuery = useWorkflows();
  const datasetsQuery = useDatasets();
  const serverQuery = useServerStatus();
  const setAgentOpen = useAgentStore((state) => state.setOpen);
  const workflows = workflowsQuery.data ?? [];
  const counts = useMemo(() => {
    const result = { running: 0, waiting: 0, failed: 0, completed: 0 };
    for (const flow of workflows) {
      if (flow.status === 'running') result.running += 1;
      else if (flow.status.startsWith('waiting_')) result.waiting += 1;
      else if (flow.status === 'failed') result.failed += 1;
      else if (flow.status === 'completed') result.completed += 1;
    }
    return result;
  }, [workflows]);

  const inspector = (
    <div className={styles.inspector}>
      <section className={styles.section}>
        <span className={styles.label}>AGENT AUTOMATION</span>
        <h3>人工门禁不会被绕过</h3>
        <p>Agent 可以启动采集、准备数据、控制 Modal 和训练队列，但最终审核、裁剪与测试确认仍需你操作。</p>
      </section>
      <section className={styles.section}>
        <span className={styles.label}>流程概览</span>
        <div className={styles.facts}>
          <div><span>运行中</span><strong>{counts.running}</strong></div>
          <div><span>等待人工</span><strong>{counts.waiting}</strong></div>
          <div><span>失败</span><strong>{counts.failed}</strong></div>
          <div><span>完成</span><strong>{counts.completed}</strong></div>
        </div>
      </section>
      <section className={styles.section}>
        <span className={styles.label}>如何开始</span>
        <p>在 Agent 面板里描述目标，例如“用已有数据集训练并自动归档 LoRA”。Agent 会创建持久工作流。</p>
        <Button size="sm" variant="accent" icon="sparkles" onClick={() => setAgentOpen(true)}>交给 Agent</Button>
      </section>
    </div>
  );

  return (
    <AppShell
      activeStage="workflows"
      serverOnline={Boolean(serverQuery.data?.running)}
      statusText="Agent 工作流"
      navState={{ workflows: { badge: counts.waiting || workflows.length, status: counts.waiting ? 'attention' : workflows.length ? 'active' : 'idle' } }}
      onNavigate={(stage) => {
        if (stage === 'library') navigate('/library');
        else if (stage === 'collect') navigate('/collect');
        else if (stage === 'queue') navigate('/train');
        else if (stage === 'workflows') navigate('/workflows');
        else if (stage === 'settings') navigate('/settings');
      }}
      onOpenProject={(project) => {
        const summary = datasetsQuery.data?.find((item) => item.name === project);
        navigate(`/project/${encodeURIComponent(project)}/${summary ? nextProjectStage(summary) : 'curate'}`);
      }}
      datasets={datasetsQuery.data ?? []}
      inspectorTitle="工作流概览"
      inspectorEyebrow="AGENT FLOW"
      inspector={inspector}
      commandBar={
        <CommandBar
          left={<span className={styles.barMeta}>{workflows.length} 个流程 · {counts.waiting} 个等待人工</span>}
          center={<span>{counts.running ? `${counts.running} 个流程运行中` : 'Agent 等待新任务'}</span>}
          actions={<>
            <Button icon="refresh" onClick={() => void client.invalidateQueries({ queryKey: queryKeys.workflows })} disabled={workflowsQuery.isFetching}>刷新</Button>
            <Button variant="primary" icon="sparkles" onClick={() => setAgentOpen(true)}>让 Agent 启动流程</Button>
          </>}
        />
      }
    >
      <div className={styles.page}>
        <div className={styles.pageHeader}>
          <div>
            <span className={styles.kicker}>AGENT WORKFLOWS</span>
            <h1>工作流</h1>
            <p>从采集到正式训练与产物归档的持久流程。等待人工的节点会明确标出，不会在后台自动通过。</p>
          </div>
          <div className={styles.metrics}>
            <div><span>运行</span><strong>{counts.running}</strong></div>
            <div><span>待人工</span><strong>{counts.waiting}</strong></div>
            <div><span>失败</span><strong>{counts.failed}</strong></div>
            <div><span>完成</span><strong>{counts.completed}</strong></div>
          </div>
        </div>

        {workflowsQuery.isLoading ? (
          <div className={styles.loading}>正在读取 Agent 工作流…</div>
        ) : workflowsQuery.isError ? (
          <EmptyState icon="warning" title="无法读取工作流" action={<Button onClick={() => workflowsQuery.refetch()}>重试</Button>}>
            {workflowsQuery.error instanceof Error ? workflowsQuery.error.message : '服务端没有返回工作流数据。'}
          </EmptyState>
        ) : workflows.length === 0 ? (
          <EmptyState icon="workflow" title="还没有 Agent 工作流" action={<Button variant="accent" icon="sparkles" onClick={() => setAgentOpen(true)}>让 Agent 开始</Button>}>
            在 Agent 对话里描述目标。工作流会持久保存，即使关闭页面也能继续轮询人工审核与训练状态。
          </EmptyState>
        ) : (
          <div className={styles.cards}>
            {workflows.map((workflow) => {
              const current = workflowCurrentStep(workflow);
              return (
                <button
                  type="button"
                  className={styles.card}
                  key={workflow.id}
                  onClick={() => navigate(`/workflows/${workflow.id}`)}
                  aria-label={`打开工作流 ${workflow.name}`}
                >
                  <div className={styles.cardHead}>
                    <div><span className={styles.kicker}>{workflow.mode === 'collect' ? 'COLLECT → TRAIN' : 'EXISTING → TRAIN'}</span><h2>{workflow.name}</h2></div>
                    <Badge tone={workflowTone(workflow.status)} dot>{WORKFLOW_STATUS_LABEL[workflow.status]}</Badge>
                  </div>
                  <div className={styles.miniFlow} aria-hidden="true">
                    {workflow.steps.map((step) => <span key={step.key} data-status={step.status} title={step.label} />)}
                  </div>
                  <div className={styles.current}>
                    <strong>{current?.label || '已完成'}</strong>
                    <span>{current?.detail || '所有步骤处理完毕'}</span>
                  </div>
                  <Progress value={workflowProgress(workflow)} />
                  <div className={styles.cardFoot}>
                    <span>{workflow.artifacts.length ? `${workflow.artifacts.length} 个产物` : '暂无产物'}</span>
                    <span>{formatDate(workflow.updated)}</span>
                    <span className={styles.open}>查看流程图 →</span>
                  </div>
                  {workflow.error && <p className={styles.error}>{workflow.error}</p>}
                </button>
              );
            })}
          </div>
        )}
      </div>
    </AppShell>
  );
}
