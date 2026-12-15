import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import {
  Badge,
  StudioIcon,
  WorkbenchShell,
  useToast,
  useStudioPreferences,
  type CommandItem,
  type IconName,
} from '@xmsthc/studio-ui';
import type { DatasetSummary, WorkspaceStage } from '../api/types';
import type { ServerInfo } from '../api/types';
import { useServerInfo } from '../api/hooks';
import { useStudioSource } from '../app/DataSourceContext';
import { useAgentStore } from '../store/agent';
import { usePreviewMode } from '../app/PreviewContext';
import { normalizeWorkspaceSettingsTab, type WorkspaceSettingsTab } from '../app/workspaceSettings';
import { FOCUS_AGENT_INPUT_EVENT, isAgentPagePath } from '../app/workspaceRoutes';
import { WorkspaceSettingsModal } from './WorkspaceSettingsModal';
import { StepSettings } from './StepSettings';
import {
  ServerRestartTimeoutError,
  reloadPage,
  waitForRestartedServer,
} from './serverRestart';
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
  inspectorTitle?: string;
  inspectorEyebrow?: string;
  inspector?: ReactNode | null;
  inspectorActions?: ReactNode;
  commandBar?: ReactNode;
  preview?: boolean;
  children: ReactNode;
}

const NAV_ITEMS: Array<{ stage: WorkspaceStage; label: string; icon: IconName }> = [
  { stage: 'library', label: '数据集库', icon: 'library' },
  { stage: 'collect', label: '采集', icon: 'collect' },
  { stage: 'queue', label: '训练队列', icon: 'list' },
  { stage: 'agent', label: 'Agent 对话', icon: 'sparkles' },
  { stage: 'workflows', label: '工作流', icon: 'workflow' },
  { stage: 'runtimes', label: '后端控制', icon: 'server' },
];

const STAGE_COMMANDS: Array<{ stage: WorkspaceStage; label: string; keywords: string; projectOnly?: boolean }> = [
  { stage: 'library', label: '前往数据集库', keywords: 'library gallery 数据集' },
  { stage: 'collect', label: '开始新的采集', keywords: 'collect 采集 抓取' },
  { stage: 'queue', label: '查看训练队列', keywords: 'train queue 训练 队列' },
  { stage: 'agent', label: '打开 Agent 对话', keywords: 'agent chat conversation 对话 会话' },
  { stage: 'workflows', label: '查看 Agent 工作流', keywords: 'workflow agent 自动化 流程' },
  { stage: 'runtimes', label: '打开后端控制', keywords: 'backend runtime modal fizgig comfyui caption 启停 后端' },
  { stage: 'curate', label: '审核当前项目', keywords: 'review curate 审核', projectOnly: true },
  { stage: 'caption', label: '打标当前项目', keywords: 'caption 打标', projectOnly: true },
  { stage: 'upscale', label: '放大当前项目', keywords: 'upscale comfyui 放大', projectOnly: true },
  { stage: 'crop', label: '裁剪当前项目', keywords: 'crop 裁剪 放大图', projectOnly: true },
  { stage: 'package', label: '组装与导出当前项目', keywords: 'package export 打包 导出', projectOnly: true },
];

function formatUptime(seconds?: number): string {
  if (seconds === undefined) return '运行中';
  if (seconds < 60) return '刚刚启动';
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes} 分钟`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours} 小时`;
  return `${Math.floor(hours / 24)} 天`;
}

function serverTitle(info: ServerInfo): string {
  const parts = [`Web 服务 pid ${info.pid ?? '?'} · v${info.version}`];
  if (info.reload) parts.push('热重载已开启');
  if (info.stale) parts.push('源码比进程新：重启后生效');
  if (info.root) parts.push(info.root);
  return parts.join('\n');
}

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
  const routerNavigate = useNavigate();
  const location = useLocation();
  const agentPage = isAgentPagePath(location.pathname);
  const inPreview = usePreviewMode();
  const showPreview = preview ?? inPreview;
  const previewRoute = location.pathname === '/preview' || location.pathname.startsWith('/preview/');
  const agentOpen = useAgentStore((state) => state.open);
  const toggleAgent = useAgentStore((state) => state.toggle);
  const { theme, toggleTheme } = useStudioPreferences();
  const source = useStudioSource();
  const { pushToast } = useToast();
  const serverInfo = useServerInfo().data;
  const [restartPhase, setRestartPhase] = useState<'idle' | 'requesting' | 'waiting'>('idle');
  const restartAbortRef = useRef<AbortController | null>(null);
  const reloadTriggeredRef = useRef(false);
  const hasInspector = inspector !== undefined && inspector !== null;
  const [workspaceOpen, setWorkspaceOpen] = useState(false);
  const [workspaceTab, setWorkspaceTab] = useState<WorkspaceSettingsTab>('workspace');
  const restarting = restartPhase !== 'idle';
  const restartSuppressed = showPreview || previewRoute || Boolean(serverInfo?.reload);
  const showRestart = !restartSuppressed && (Boolean(serverInfo?.stale) || restarting);

  useEffect(() => {
    const openSettings = (event: Event) => {
      const tab = (event as CustomEvent<{ tab?: WorkspaceSettingsTab }>).detail?.tab;
      setWorkspaceTab(normalizeWorkspaceSettingsTab(tab));
      setWorkspaceOpen(true);
    };
    window.addEventListener('studio:open-workspace-settings', openSettings);
    return () => window.removeEventListener('studio:open-workspace-settings', openSettings);
  }, []);

  useEffect(() => () => {
    restartAbortRef.current?.abort();
    restartAbortRef.current = null;
  }, []);

  useEffect(() => {
    if (!restartSuppressed) return;
    restartAbortRef.current?.abort();
    restartAbortRef.current = null;
    reloadTriggeredRef.current = false;
    setRestartPhase('idle');
  }, [restartSuppressed]);

  const handleRestart = async () => {
    if (!serverInfo || restarting || restartSuppressed || !serverInfo.stale) return;
    const before = { pid: serverInfo.pid, started_at: serverInfo.started_at };
    const abort = new AbortController();
    restartAbortRef.current = abort;
    reloadTriggeredRef.current = false;
    setRestartPhase('requesting');
    try {
      const result = await source.restartServer();
      if (abort.signal.aborted) return;
      if (!result.ok || result.restarting === false) {
        throw new Error(result.error || '服务未进入重启状态');
      }
      setRestartPhase('waiting');
      await waitForRestartedServer({
        before,
        getVersion: () => source.getVersion(),
        signal: abort.signal,
      });
      if (abort.signal.aborted || reloadTriggeredRef.current) return;
      reloadTriggeredRef.current = true;
      reloadPage();
    } catch (error) {
      if (abort.signal.aborted) return;
      setRestartPhase('idle');
      const message = error instanceof ServerRestartTimeoutError
        ? '等待新服务启动超时，请稍后重试或运行 ./start.sh status 检查服务状态'
        : error instanceof Error && error.message
          ? error.message
          : '无法重启服务';
      pushToast({ message: `重启服务失败：${message}`, tone: 'danger', duration: 8000 });
    } finally {
      if (restartAbortRef.current === abort) restartAbortRef.current = null;
    }
  };

  const goBack = () => {
    const index = (window.history.state as { idx?: number } | null)?.idx;
    if (typeof index === 'number' && index > 0) routerNavigate(-1);
    else onNavigate('library');
  };

  useEffect(() => {
    const keydown = (event: KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'j') {
        event.preventDefault();
        if (agentPage) {
          window.dispatchEvent(new CustomEvent(FOCUS_AGENT_INPUT_EVENT));
          return;
        }
        toggleAgent();
      }
    };
    window.addEventListener('keydown', keydown);
    return () => window.removeEventListener('keydown', keydown);
  }, [agentPage, toggleAgent]);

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
        id: 'agent',
        label: agentPage ? '聚焦 Agent 输入框' : agentOpen ? '收起任务助手' : '打开任务助手',
        keywords: 'agent pi 助手 ⌘J',
        group: '操作',
        icon: <StudioIcon name="sparkles" size={15} />,
        run: () => {
          if (agentPage) window.dispatchEvent(new CustomEvent(FOCUS_AGENT_INPUT_EVENT));
          else toggleAgent();
        },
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
  }, [agentOpen, agentPage, datasets, onNavigate, onOpenProject, projectName, theme, toggleAgent, toggleTheme]);

  return (
    <>
    <WorkbenchShell
      brand={{
        name: 'Latent Forge',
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
        <span className={styles.crumbMuted}>{showPreview ? '可点击的完整流程演示' : '本地数据集与 LoRA 训练工作台'}</span>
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
      headerActions={
        <>
          <button
            type="button"
            className={styles.workspaceTrigger}
            onClick={() => { setWorkspaceTab('workspace'); setWorkspaceOpen(true); }}
            aria-label="工作台设置"
            title="工作台设置"
          >
            <StudioIcon name="settings" size={14} />
            <span>工作台设置</span>
          </button>
          {showPreview && (
            <button type="button" className={styles.previewExit} onClick={() => { window.location.hash = '#/library'; }}>
              退出预览
            </button>
          )}
        <span className={`${styles.statusGroup} ${showRestart ? styles.statusGroupRestart : ''}`}>
          <span className={styles.serverStatus} title={statusText}>
            <span className={`${styles.serverDot} ${serverOnline ? styles.serverOn : ''}`} />
            {serverOnline ? '打标在线' : '打标待启动'}
          </span>
          {serverInfo && (
            <span
              className={`${styles.serverStatus} ${serverInfo.stale ? styles.serverStale : ''}`}
              title={serverTitle(serverInfo)}
            >
              <span className={`${styles.serverDot} ${serverInfo.stale ? styles.serverWarn : styles.serverOn}`} />
              {serverInfo.stale
                ? '代码已更新 · 需重启'
                : `服务运行中 · ${formatUptime(serverInfo.uptime_seconds)}`}
            </span>
          )}
          {showRestart && (
            <button
              type="button"
              className={styles.restartButton}
              disabled={restarting}
              aria-busy={restarting || undefined}
              aria-label={restarting ? '正在重启服务' : '重启服务'}
              title={restarting ? '正在等待新服务启动' : '重启 Web 服务以加载最新代码'}
              onClick={() => { void handleRestart(); }}
            >
              <StudioIcon
                name="refresh"
                size={13}
                className={restarting ? styles.restartSpin : undefined}
              />
              <span>{restarting ? '重启中…' : '重启服务'}</span>
            </button>
          )}
        </span>
        </>
      }
      onBack={goBack}
      backLabel="返回上一页"
      commandBar={commandBar}
      commands={commands}
      railFooter={<><span>LOCAL</span><span>v0.16</span></>}
    >
      {hasInspector && (
        <StepSettings
          className={styles.stepSettings}
          eyebrow={inspectorEyebrow}
          title={inspectorTitle}
          actions={inspectorActions}
        >
          {inspector}
        </StepSettings>
      )}
      {children}
    </WorkbenchShell>
    <WorkspaceSettingsModal
      open={workspaceOpen}
      onClose={() => setWorkspaceOpen(false)}
      tab={workspaceTab}
      onTabChange={setWorkspaceTab}
    />
    </>
  );
}
