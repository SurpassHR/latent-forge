import { lazy, Suspense, useEffect, useMemo, type ReactNode } from 'react';
import {
  Badge,
  StudioIcon,
  WorkbenchShell,
  useStudioPreferences,
  type CommandItem,
  type IconName,
} from '@xmsthc/studio-ui';
import type { DatasetSummary, WorkspaceStage } from '../api/types';
import { useAgentStore } from '../store/agent';
import { useAgentSettings } from '../api/hooks';
import { usePreviewMode } from '../app/PreviewContext';
import styles from './AppShell.module.css';

export interface StageNavState {
  status?: 'idle' | 'active' | 'done' | 'attention';
  badge?: string | number;
}

interface AppShellProps {
  activeStage: WorkspaceStage;
  projectName?: string;
  projectSubtitle?: string;
  serverOnline: boolean;
  statusText?: string;
  navState?: Partial<Record<WorkspaceStage, StageNavState>>;
  onNavigate: (stage: WorkspaceStage) => void;
  onOpenProject?: (name: string) => void;
  datasets?: DatasetSummary[];
  inspectorTitle: string;
  inspectorEyebrow?: string;
  inspector: ReactNode;
  inspectorActions?: ReactNode;
  commandBar?: ReactNode;
  preview?: boolean;
  children: ReactNode;
}

const NAV_ITEMS: Array<{ stage: WorkspaceStage; label: string; icon: IconName }> = [
  { stage: 'library', label: '数据集库', icon: 'library' },
  { stage: 'collect', label: '采集', icon: 'collect' },
  { stage: 'queue', label: '训练队列', icon: 'list' },
  { stage: 'workflows', label: '工作流', icon: 'workflow' },
];

const STAGE_COMMANDS: Array<{ stage: WorkspaceStage; label: string; keywords: string; projectOnly?: boolean }> = [
  { stage: 'library', label: '前往数据集库', keywords: 'library gallery 数据集' },
  { stage: 'collect', label: '开始新的采集', keywords: 'collect 采集 抓取' },
  { stage: 'queue', label: '查看训练队列', keywords: 'train queue 训练 队列' },
  { stage: 'workflows', label: '查看 Agent 工作流', keywords: 'workflow agent 自动化 流程' },
  { stage: 'settings', label: 'Provider 与模型设置', keywords: 'provider model 模型 codex 设置' },
  { stage: 'curate', label: '审核当前项目', keywords: 'review curate 审核', projectOnly: true },
  { stage: 'caption', label: '打标当前项目', keywords: 'caption 打标', projectOnly: true },
  { stage: 'upscale', label: '放大当前项目', keywords: 'upscale comfyui 放大', projectOnly: true },
  { stage: 'crop', label: '裁剪当前项目', keywords: 'crop 裁剪 放大图', projectOnly: true },
  { stage: 'package', label: '组装与导出当前项目', keywords: 'package export 打包 导出', projectOnly: true },
];

const AgentPanel = lazy(() => import('./AgentPanel').then((module) => ({ default: module.AgentPanel })));

export function AppShell({
  activeStage,
  projectName,
  projectSubtitle,
  serverOnline,
  statusText,
  navState = {},
  onNavigate,
  onOpenProject,
  datasets = [],
  inspectorTitle,
  inspectorEyebrow = '检查器',
  inspector,
  inspectorActions,
  commandBar,
  preview,
  children,
}: AppShellProps) {
  const inPreview = usePreviewMode();
  const showPreview = preview ?? inPreview;
  const agentOpen = useAgentStore((state) => state.open);
  const toggleAgent = useAgentStore((state) => state.toggle);
  const modelSettings = useAgentSettings().data;
  const { theme, density, toggleTheme, toggleDensity } = useStudioPreferences();
  const modelProvider = modelSettings?.provider;
  const modelSelection = modelSettings?.selection;
  const modelHealth = modelSettings?.validation.status;
  const modelLabel = modelSelection?.model_id?.split('/').at(-1) || '选择模型';

  useEffect(() => {
    const keydown = (event: KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'j') {
        event.preventDefault();
        toggleAgent();
      }
    };
    window.addEventListener('keydown', keydown);
    return () => window.removeEventListener('keydown', keydown);
  }, [toggleAgent]);

  const commands = useMemo<CommandItem[]>(() => {
    const stages = STAGE_COMMANDS
      .filter((command) => !command.projectOnly || Boolean(projectName))
      .map((command) => ({
        id: `stage-${command.stage}`,
        label: command.label,
        keywords: command.keywords,
        group: '跳转',
        icon: <StudioIcon name="arrow-right" size={15} />,
        run: () => onNavigate(command.stage),
      }));
    const preferences: CommandItem[] = [
      {
        id: 'theme',
        label: `切换为${theme === 'dark' ? '亮色' : '暗色'}主题`,
        keywords: 'theme 主题 亮色 暗色',
        group: '界面',
        icon: <StudioIcon name={theme === 'dark' ? 'sun' : 'moon'} size={15} />,
        run: toggleTheme,
      },
      {
        id: 'density',
        label: `切换为${density === 'compact' ? '舒适' : '紧凑'}密度`,
        keywords: 'density 密度 紧凑 舒适',
        group: '界面',
        icon: <StudioIcon name={density === 'compact' ? 'grid' : 'list'} size={15} />,
        run: toggleDensity,
      },
      {
        id: 'agent',
        label: agentOpen ? '收起任务助手' : '打开任务助手',
        keywords: 'agent codex 助手 ⌘J',
        group: '操作',
        icon: <StudioIcon name="sparkles" size={15} />,
        run: toggleAgent,
      },
    ];
    const projects = datasets.slice(0, 8).map((dataset) => ({
      id: `project-${dataset.name}`,
      label: dataset.name,
      keywords: dataset.trigger,
      group: '项目',
      meta: `${dataset.images} 张 · ${dataset.captioned} 已打标`,
      icon: <StudioIcon name="folder" size={15} />,
      run: () => onOpenProject?.(dataset.name),
    }));
    return [...stages, ...preferences, ...projects];
  }, [agentOpen, datasets, density, onNavigate, onOpenProject, projectName, theme, toggleAgent, toggleDensity, toggleTheme]);

  return (
    <WorkbenchShell
      brand={{
        name: 'LoRA Studio',
        badge: showPreview ? <Badge tone="accent">设计预览</Badge> : undefined,
        onClick: () => onNavigate('library'),
      }}
      breadcrumbs={projectName ? (
        <>
          <span className={styles.crumbRoot}>项目</span>
          <StudioIcon name="chevron-right" size={13} />
          <strong className={styles.crumbStrong}>{projectName}</strong>
          {projectSubtitle && <span className={styles.projectSub}>{projectSubtitle}</span>}
        </>
      ) : (
        <span className={styles.crumbMuted}>{showPreview ? '可点击的完整流程演示' : '本地数据集生产工作台'}</span>
      )}
      navItems={NAV_ITEMS.map((item) => ({
        id: item.stage,
        label: item.label,
        icon: <StudioIcon name={item.icon} size={17} />,
        badge: navState[item.stage]?.badge,
        status: navState[item.stage]?.status,
      }))}
      activeNavId={activeStage}
      onNavigate={(id) => onNavigate(id as WorkspaceStage)}
      status={<span className={styles.serverStatus} title={statusText}><span className={`${styles.serverDot} ${serverOnline ? styles.serverOn : ''}`} />{serverOnline ? '打标在线' : '打标待启动'}</span>}
      headerActions={
        <>
          <button
            type="button"
            className={`${styles.agentTrigger} ${agentOpen ? styles.agentTriggerActive : ''}`}
            onClick={toggleAgent}
            title="Agent 任务助手（⌘J）"
          >
            <StudioIcon name="sparkles" size={15} />
            <span>Agent</span>
            <kbd>⌘J</kbd>
          </button>
          <button
            type="button"
            className={`${styles.modelTrigger} ${modelHealth === 'invalid' ? styles.modelInvalid : ''}`}
            onClick={() => { window.location.hash = showPreview ? '#/preview/settings' : '#/settings'; }}
            title="Provider / Models 设置"
            aria-label="Provider 与模型设置"
          >
            <span className={styles.modelDot} data-state={modelHealth || 'unknown'} />
            <span className={styles.modelProvider}>{modelProvider?.name || modelSelection?.provider_id || '模型'}</span>
            <span className={styles.modelName}>{modelLabel}</span>
          </button>
          {showPreview && (
            <button type="button" className={styles.previewExit} onClick={() => { window.location.hash = '#/library'; }}>
              退出预览
            </button>
          )}
        </>
      }
      inspectorTitle={inspectorTitle}
      inspectorEyebrow={inspectorEyebrow}
      inspector={inspector}
      inspectorActions={inspectorActions}
      inspectorStorageKey="lora-studio-inspector"
      commandBar={commandBar}
      commands={commands}
      railFooter={<><span>LOCAL</span><span>v0.16</span></>}
      assistant={agentOpen ? (
        <Suspense fallback={null}>
          <AgentPanel projectName={projectName} stage={activeStage} />
        </Suspense>
      ) : undefined}
    >
      {children}
    </WorkbenchShell>
  );
}
