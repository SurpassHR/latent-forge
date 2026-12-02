import { Navigate, createHashRouter, useParams } from 'react-router-dom';
import { LibraryPage } from '../features/library/LibraryPage';
import { CollectPage } from '../features/collect/CollectPage';
import { CuratePage } from '../features/curate/CuratePage';
import { CaptionPage } from '../features/caption/CaptionPage';
import { UpscalePage } from '../features/upscale/UpscalePage';
import { CropPage } from '../features/crop/CropPage';
import { PackagePage } from '../features/package/PackagePage';
import { TrainPage } from '../features/train/TrainPage';
import { I2iPairingPage } from '../features/i2i/I2iPairingPage';
import { DatasetStartPage } from '../features/i2i/DatasetStartPage';
import { TrainingQueuePage } from '../features/train/TrainingQueuePage';
import { WorkflowsPage } from '../features/workflows/WorkflowsPage';
import { WorkflowDetailPage } from '../features/workflows/WorkflowDetailPage';
import { RuntimesPage } from '../features/runtimes/RuntimesPage';
import { AgentPage } from '../features/agent/AgentPage';
import { PreviewPage } from '../preview/PreviewPage';
import { ApiLayout } from './ApiLayout';
import { useDatasets, useJobs } from '../api/hooks';
import { nextProjectStage } from '../lib/project';
import { Loading } from '@xmsthc/studio-ui';

function ProjectRedirect() {
  const { name = '' } = useParams();
  const datasetsQuery = useDatasets();
  if (datasetsQuery.isLoading) return <Loading label="正在定位项目阶段…" />;
  const dataset = datasetsQuery.data?.find((item) => item.name === name);
  const stage = dataset ? nextProjectStage(dataset) : 'curate';
  return <Navigate replace to={`/project/${encodeURIComponent(name)}/${stage}`} />;
}

function LegacyStageRedirect({ stage }: { stage: 'review' | 'crop' | 'caption' | 'upscale' }) {
  const datasetsQuery = useDatasets();
  const jobsQuery = useJobs();
  if (datasetsQuery.isLoading || jobsQuery.isLoading) return <Loading label="正在定位旧入口…" />;
  const datasets = datasetsQuery.data ?? [];
  const reviewJob = jobsQuery.data?.find((entry) => entry.status === 'review');
  if (stage === 'review' && reviewJob) {
    return <Navigate replace to={`/project/${encodeURIComponent(reviewJob.name)}/curate`} />;
  }
  const project = stage === 'caption'
    ? datasets.find((entry) => entry.built && entry.captioned < entry.images) ?? datasets.find((entry) => entry.built)
    : datasets.find((entry) => entry.built && entry.has_raw);
  if (project) return <Navigate replace to={`/project/${encodeURIComponent(project.name)}/${stage}`} />;
  return <Navigate replace to="/library" />;
}

function PreviewProjectRedirect() {
  const { name = '' } = useParams();
  const datasetsQuery = useDatasets();
  if (datasetsQuery.isLoading) return <Loading label="正在装载预览项目…" />;
  const dataset = datasetsQuery.data?.find((item) => item.name === name);
  const stage = dataset ? nextProjectStage(dataset) : 'curate';
  return <Navigate replace to={`/preview/project/${encodeURIComponent(name)}/${stage}`} />;
}

function PreviewReviewRedirect() {
  const jobsQuery = useJobs();
  const job = jobsQuery.data?.find((entry) => entry.status === 'review');
  if (jobsQuery.isLoading) return <Loading label="正在查找预览审核…" />;
  return job
    ? <Navigate replace to={`/preview/project/${encodeURIComponent(job.name)}/curate`} />
    : <Navigate replace to="/preview/library" />;
}

export const router = createHashRouter([
  {
    path: '/',
    element: <ApiLayout />,
    children: [
      { index: true, element: <Navigate replace to="/library" /> },
      { path: 'library', element: <LibraryPage /> },
      { path: 'collect', element: <CollectPage /> },
      { path: 'train', element: <TrainingQueuePage /> },
      { path: 'train/:name', element: <TrainingQueuePage /> },
      { path: 'agent', element: <AgentPage /> },
      { path: 'agent/:sessionId', element: <AgentPage /> },
      { path: 'workflows', element: <WorkflowsPage /> },
      { path: 'workflows/:id', element: <WorkflowDetailPage /> },
      { path: 'runtimes', element: <RuntimesPage /> },
      { path: 'project/:name', element: <ProjectRedirect /> },
      { path: 'project/:name/start', element: <DatasetStartPage /> },
      { path: 'project/:name/pairs', element: <I2iPairingPage /> },
      { path: 'project/:name/curate', element: <CuratePage /> },
      { path: 'project/:name/caption', element: <CaptionPage /> },
      { path: 'project/:name/upscale', element: <UpscalePage /> },
      { path: 'project/:name/crop', element: <CropPage /> },
      { path: 'project/:name/package', element: <PackagePage /> },
      { path: 'project/:name/train', element: <TrainPage /> },
      { path: 'gallery', element: <Navigate replace to="/library" /> },
      { path: 'gallery/:name', element: <ProjectRedirect /> },
      { path: 'review', element: <LegacyStageRedirect stage="review" /> },
      { path: 'crop', element: <LegacyStageRedirect stage="crop" /> },
      { path: 'caption', element: <LegacyStageRedirect stage="caption" /> },
      { path: 'upscale', element: <LegacyStageRedirect stage="upscale" /> },
    ],
  },
  {
    path: '/preview',
    element: <PreviewPage />,
    children: [
      { index: true, element: <Navigate replace to="/preview/library" /> },
      { path: 'library', element: <LibraryPage /> },
      { path: 'collect', element: <CollectPage /> },
      { path: 'train', element: <TrainingQueuePage /> },
      { path: 'train/:name', element: <TrainingQueuePage /> },
      { path: 'agent', element: <AgentPage /> },
      { path: 'agent/:sessionId', element: <AgentPage /> },
      { path: 'workflows', element: <WorkflowsPage /> },
      { path: 'workflows/:id', element: <WorkflowDetailPage /> },
      { path: 'runtimes', element: <RuntimesPage /> },
      { path: 'project/:name', element: <PreviewProjectRedirect /> },
      { path: 'project/:name/start', element: <DatasetStartPage /> },
      { path: 'project/:name/pairs', element: <I2iPairingPage /> },
      { path: 'project/:name/curate', element: <CuratePage /> },
      { path: 'project/:name/caption', element: <CaptionPage /> },
      { path: 'project/:name/upscale', element: <UpscalePage /> },
      { path: 'project/:name/crop', element: <CropPage /> },
      { path: 'project/:name/package', element: <PackagePage /> },
      { path: 'project/:name/train', element: <TrainPage /> },
      { path: 'review', element: <PreviewReviewRedirect /> },
      { path: 'crop', element: <PreviewReviewRedirect /> },
    ],
  },
  { path: '*', element: <Navigate replace to="/library" /> },
]);
