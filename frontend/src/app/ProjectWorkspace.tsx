import { useMemo, useState, type ReactNode } from 'react';
import { useWorkspaceNavigate } from './useWorkspaceNavigate';
import { workspaceStagePath } from './workspaceRoutes';
import { AppShell, type StageNavState } from '../components/AppShell';
import { StepSettings } from '../components/StepSettings';
import { EmptyState, IconButton, Loading } from '@xmsthc/studio-ui';
import { useDataset, useDatasets, useJobs, useServerStatus } from '../api/hooks';
import { nextProjectStage } from '../lib/project';
import type { ProjectStage, WorkspaceStage } from '../api/types';
import styles from './ProjectWorkspace.module.css';
import { Icon, type IconName } from '@xmsthc/studio-ui';
import { DatasetConfigModal } from '../components/DatasetConfigModal';

const PIPELINE_T2I: Array<{ stage: ProjectStage; label: string; icon: IconName }> = [
  { stage: 'start', label: '开始', icon: 'plus' },
  { stage: 'curate', label: '审核', icon: 'curate' },
  { stage: 'upscale', label: '放大', icon: 'upscale' },
  { stage: 'crop', label: '裁剪', icon: 'crop' },
  { stage: 'caption', label: '打标', icon: 'caption' },
  { stage: 'package', label: '组装与导出', icon: 'package' },
  { stage: 'train', label: '训练', icon: 'play' },
];

const PIPELINE_I2I: Array<{ stage: ProjectStage; label: string; icon: IconName }> = [
  { stage: 'pairs', label: '配对', icon: 'grid' },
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
  const hasDataset = Boolean(dataset);
  const datasetTrigger = dataset?.trigger;
  const datasetScheme = dataset?.scheme;
  const datasetSeries = dataset?.series;
  const datasetType = dataset?.type;
  const datasetEditInstruction = dataset?.edit_instruction;
  const datasetCaptionMode = dataset?.caption_mode;
  const configDataset = useMemo(() => (hasDataset ? {
    name, trigger: datasetTrigger, scheme: datasetScheme,
    series: datasetSeries, type: datasetType,
    edit_instruction: datasetEditInstruction, caption_mode: datasetCaptionMode,
  } : null), [
    hasDataset, name, datasetTrigger, datasetScheme, datasetSeries,
    datasetType, datasetEditInstruction, datasetCaptionMode,
  ]);
  const pipeline = dataset?.type === 'i2i' ? PIPELINE_I2I : PIPELINE_T2I;
  const i2i = dataset?.i2i;
  const i2iPairs = i2i?.pairs.length ?? 0;

  const reviewJob = jobs.find((job) => job.name === name && job.status === 'review');
  const runningJob = jobs.find((job) => job.name === name && ['queued', 'running', 'review'].includes(job.status));
  const navState: Partial<Record<WorkspaceStage, StageNavState>> = {
    library: { badge: datasets.length },
    start: dataset?.type === 'i2i' ? undefined
      : dataset?.empty ? { status: 'attention' } : { status: 'done' },
    pairs: dataset?.type === 'i2i'
      ? (i2i && i2iPairs > 0 && i2i.finalized
        ? { status: 'done' }
        : i2iPairs > 0 ? { status: 'attention', badge: i2iPairs } : { status: 'idle' })
      : undefined,
    curate: reviewJob
      ? { status: 'attention', badge: reviewJob.parked ? '暂' : '审' }
      : dataset && (dataset.reviewed || dataset.built !== false)
        ? { status: 'done' }
        : runningJob
          ? { status: 'active' }
          : { status: 'idle' },
    upscale: dataset?.upscale_done
      ? { status: 'done' }
      : dataset ? { status: 'attention', badge: '放' } : undefined,
    crop: dataset?.crop_done
      ? { status: 'done' }
      : dataset?.hr_src ? { status: 'attention', badge: '裁' } : undefined,
    caption: dataset?.type === 'i2i'
      ? (i2i && i2iPairs > 0 && i2i.sides.end.captioned >= i2iPairs
        ? { status: 'done' }
        : { status: 'attention', badge: i2i ? Math.max(0, i2iPairs - i2i.sides.end.captioned) : 0 })
      : !dataset
      ? undefined
      : dataset.items.every((item) => item.captioned)
        ? { status: 'done' }
        : { status: 'attention', badge: dataset.items.filter((item) => !item.captioned).length },
    package: dataset && dataset.built !== false ? { status: 'done' } : undefined,
    train: dataset?.built ? { status: 'idle' } : undefined,
  };

  const title = dataset?.type === 'i2i'
    ? `${i2iPairs} 对 · ${i2i?.sides.end.captioned ?? 0} 已打标`
    : dataset ? `${dataset.items.length} 张 · ${dataset.items.filter((item) => item.captioned).length} 已打标` : undefined;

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
      onNavigate={(nextStage) => navigate(workspaceStagePath(nextStage, name))}
      onOpenProject={(project) => {
        const summary = datasets.find((item) => item.name === project);
        navigate(`/project/${encodeURIComponent(project)}/${summary ? nextProjectStage(summary) : 'package'}`);
      }}
      commandBar={commandBar}
    >
      <div className={styles.pipeline}>
        <div className={styles.pipelineHead}>
          <span className={styles.pipelineLabel}>数据集流水线</span>
          <span className={styles.pipelineMeta}>{title || '正在读取项目…'}</span>
        </div>
        <div className={styles.pipelineTabs}>
          {pipeline.map((item) => {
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
        <EmptyState icon="warning" title="无法打开项目">
          {datasetQuery.error instanceof Error ? datasetQuery.error.message : '项目不存在或服务已离线。'}
        </EmptyState>
      ) : (
        <div className={styles.stepLayout}>
          <div className={styles.stepMain}>{children}</div>
          <aside className={styles.stepRail}>
            <StepSettings
              eyebrow={inspectorEyebrow}
              title={inspectorTitle}
              actions={inspectorActions}
            >
              {inspector}
            </StepSettings>
          </aside>
        </div>
      )}
    </AppShell>
    <DatasetConfigModal
      dataset={configDataset}
      open={configOpen}
      onClose={() => setConfigOpen(false)}
      onSaved={(result) => {
        if (result.renamed) navigate(`/project/${encodeURIComponent(result.name)}/${stage}`);
      }}
    />
    </>
  );
}
