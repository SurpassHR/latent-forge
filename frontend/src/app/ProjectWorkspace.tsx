import { useState, type ReactNode } from 'react';
import { useWorkspaceNavigate } from './useWorkspaceNavigate';
import { AppShell, type StageNavState } from '../components/AppShell';
import { Button, EmptyState, IconButton, Loading } from '@xmsthc/studio-ui';
import { useDataset, useDatasets, useJobs, useServerStatus } from '../api/hooks';
import { nextProjectStage } from '../lib/project';
import type { ProjectStage, WorkspaceStage } from '../api/types';
import styles from './ProjectWorkspace.module.css';
import { Icon, type IconName } from '@xmsthc/studio-ui';
import { DatasetConfigModal } from '../components/DatasetConfigModal';

const PIPELINE: Array<{ stage: ProjectStage; label: string; icon: IconName }> = [
  { stage: 'curate', label: '审核', icon: 'curate' },
  { stage: 'upscale', label: '放大', icon: 'upscale' },
  { stage: 'crop', label: '裁剪', icon: 'crop' },
  { stage: 'caption', label: '打标', icon: 'caption' },
  { stage: 'package', label: '组装与导出', icon: 'package' },
  { stage: 'train', label: '训练', icon: 'play' },
];

export function ProjectWorkspace({
  name,
  stage,
  inspectorTitle,
  inspectorEyebrow,
  inspector,
  inspectorActions,
  commandBar,
  children,
}: {
  name: string;
  stage: ProjectStage;
  inspectorTitle: string;
  inspectorEyebrow?: string;
  inspector: ReactNode;
  inspectorActions?: ReactNode;
  commandBar?: ReactNode;
  children: ReactNode;
}) {
  const navigate = useWorkspaceNavigate();
  const datasetsQuery = useDatasets();
  const datasetQuery = useDataset(name);
  const jobsQuery = useJobs();
  const serverQuery = useServerStatus();
  const datasets = datasetsQuery.data ?? [];
  const dataset = datasetQuery.data;
  const jobs = jobsQuery.data ?? [];
  const [configOpen, setConfigOpen] = useState(false);

  const reviewJob = jobs.find((job) => job.name === name && job.status === 'review');
  const runningJob = jobs.find((job) => job.name === name && ['queued', 'running', 'review'].includes(job.status));
  const navState: Partial<Record<WorkspaceStage, StageNavState>> = {
    library: { badge: datasets.length },
    curate: reviewJob
      ? { status: 'attention', badge: reviewJob.parked ? '暂' : '审' }
      : dataset && dataset.built !== false
        ? { status: 'done' }
        : runningJob
          ? { status: 'active' }
          : { status: 'idle' },
    upscale: dataset && dataset.hr_src
      ? { status: 'done' }
      : dataset ? { status: 'attention', badge: '放' } : undefined,
    crop: dataset?.crop_done
      ? { status: 'done' }
      : dataset?.hr_src ? { status: 'attention', badge: '裁' } : undefined,
    caption: !dataset
      ? undefined
      : dataset.items.every((item) => item.captioned)
        ? { status: 'done' }
        : { status: 'attention', badge: dataset.items.filter((item) => !item.captioned).length },
    package: dataset && dataset.built !== false ? { status: 'done' } : undefined,
    train: dataset?.built ? { status: 'idle' } : undefined,
  };

  const title = dataset ? `${dataset.items.length} 张 · ${dataset.items.filter((item) => item.captioned).length} 已打标` : undefined;

  return (
    <>
    <AppShell
      activeStage="library"
      projectName={name}
      projectSubtitle={title}
      serverOnline={Boolean(serverQuery.data?.running)}
      statusText={runningJob ? `任务运行中 · ${Math.round((runningJob.progress || 0) * 100)}%` : '本地打标服务'}
      navState={navState}
      datasets={datasets}
      onNavigate={(nextStage) => {
        if (nextStage === 'library') navigate('/library');
        else if (nextStage === 'collect') navigate('/collect');
        else if (nextStage === 'queue') navigate('/train');
        else if (nextStage === 'workflows') navigate('/workflows');
        else if (nextStage === 'settings') navigate('/settings');
        else navigate(`/project/${encodeURIComponent(name)}/${nextStage}`);
      }}
      onOpenProject={(project) => {
        const summary = datasets.find((item) => item.name === project);
        navigate(`/project/${encodeURIComponent(project)}/${summary ? nextProjectStage(summary) : 'package'}`);
      }}
      inspectorTitle={inspectorTitle}
      inspectorEyebrow={inspectorEyebrow}
      inspector={inspector}
      inspectorActions={inspectorActions}
      commandBar={commandBar}
    >
      <div className={styles.pipeline}>
        <div className={styles.pipelineHead}>
          <span className={styles.pipelineLabel}>数据集流水线</span>
          <span className={styles.pipelineMeta}>{title || '正在读取项目…'}</span>
        </div>
        <div className={styles.pipelineTabs}>
          {PIPELINE.map((item) => {
            const state = navState[item.stage];
            return (
              <button
                key={item.stage}
                type="button"
                className={`${styles.pipelineTab} ${stage === item.stage ? styles.pipelineTabActive : ''}`}
                onClick={() => navigate(`/project/${encodeURIComponent(name)}/${item.stage}`)}
                data-state={state?.status || 'idle'}
              >
                <Icon name={item.icon} size={13} />
                <span>{item.label}</span>
                {state?.badge !== undefined && <small>{state.badge}</small>}
                {state?.status === 'done' && <Icon name="check" size={11} />}
              </button>
            );
          })}
        </div>
        <IconButton
          icon="settings"
          label="数据集配置"
          className={styles.pipelineConfig}
          onClick={() => setConfigOpen(true)}
          disabled={!dataset}
        />
      </div>
      {datasetQuery.isLoading ? (
        <Loading label="正在读取项目…" />
      ) : datasetQuery.isError ? (
        <EmptyState icon="warning" title="无法打开项目" action={<Button onClick={() => navigate('/library')}>返回数据集库</Button>}>
          {datasetQuery.error instanceof Error ? datasetQuery.error.message : '项目不存在或服务已离线。'}
        </EmptyState>
      ) : (
        children
      )}
    </AppShell>
    <DatasetConfigModal
      dataset={dataset ? { name, trigger: dataset.trigger } : null}
      open={configOpen}
      onClose={() => setConfigOpen(false)}
      onSaved={(result) => {
        if (result.renamed) navigate(`/project/${encodeURIComponent(result.name)}/${stage}`);
      }}
    />
    </>
  );
}
