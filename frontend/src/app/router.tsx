import { Navigate, createHashRouter, useParams } from 'react-router-dom';
import { Loading } from '@xmsthc/studio-ui';
import { PreviewPage } from '../preview/PreviewPage';
import { ApiLayout } from './ApiLayout';
import { lazyRoute } from './lazyRoute';
import { RouteErrorBoundary } from './RouteErrorBoundary';
import { useDatasets, useJobs } from '../api/hooks';
import { nextProjectStage } from '../lib/project';

// Each page owns its own chunk. The persistent API layout (and the agent dock)
// stays outside these lazy boundaries, so navigation only swaps the page body.
const LibraryPage = lazyRoute('LibraryPage', () => import('../features/library/LibraryPage').then((module) => ({ default: module.LibraryPage })));
const CollectPage = lazyRoute('CollectPage', () => import('../features/collect/CollectPage').then((module) => ({ default: module.CollectPage })));
const CuratePage = lazyRoute('CuratePage', () => import('../features/curate/CuratePage').then((module) => ({ default: module.CuratePage })));
const CaptionPage = lazyRoute('CaptionPage', () => import('../features/caption/CaptionPage').then((module) => ({ default: module.CaptionPage })));
const UpscalePage = lazyRoute('UpscalePage', () => import('../features/upscale/UpscalePage').then((module) => ({ default: module.UpscalePage })));
const CropPage = lazyRoute('CropPage', () => import('../features/crop/CropPage').then((module) => ({ default: module.CropPage })));
const PackagePage = lazyRoute('PackagePage', () => import('../features/package/PackagePage').then((module) => ({ default: module.PackagePage })));
const TrainPage = lazyRoute('TrainPage', () => import('../features/train/TrainPage').then((module) => ({ default: module.TrainPage })));
const I2iPairingPage = lazyRoute('I2iPairingPage', () => import('../features/i2i/I2iPairingPage').then((module) => ({ default: module.I2iPairingPage })));
const DatasetStartPage = lazyRoute('DatasetStartPage', () => import('../features/i2i/DatasetStartPage').then((module) => ({ default: module.DatasetStartPage })));
const TrainingQueuePage = lazyRoute('TrainingQueuePage', () => import('../features/train/TrainingQueuePage').then((module) => ({ default: module.TrainingQueuePage })));
const WorkflowsPage = lazyRoute('WorkflowsPage', () => import('../features/workflows/WorkflowsPage').then((module) => ({ default: module.WorkflowsPage })));
const WorkflowDetailPage = lazyRoute('WorkflowDetailPage', () => import('../features/workflows/WorkflowDetailPage').then((module) => ({ default: module.WorkflowDetailPage })));
const RuntimesPage = lazyRoute('RuntimesPage', () => import('../features/runtimes/RuntimesPage').then((module) => ({ default: module.RuntimesPage })));
const AgentPage = lazyRoute('AgentPage', () => import('../features/agent/AgentPage').then((module) => ({ default: module.AgentPage })));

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
    errorElement: <RouteErrorBoundary />,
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
    errorElement: <RouteErrorBoundary />,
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
