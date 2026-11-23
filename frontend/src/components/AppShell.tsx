import { lazy, Suspense, useEffect, useState, type ReactNode } from 'react';
import type { DatasetSummary, WorkspaceStage } from '../api/types';
import { useStudioStore } from '../store/studio';
import { Icon, type IconName } from './Icon';
import { Badge, Button, IconButton } from './ui';
import { CommandPalette } from './CommandPalette';
import { ToastHost } from './ToastHost';
import { usePreviewMode } from '../app/PreviewContext';
import { useAgentStore } from '../store/agent';
import { useAgentSettings } from '../api/hooks';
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
  const inspectorOpen = useStudioStore((state) => state.inspectorOpen);
  const inspectorPinned = useStudioStore((state) => state.inspectorPinned);
  const toggleInspector = useStudioStore((state) => state.toggleInspector);
  const setInspectorPinned = useStudioStore((state) => state.setInspectorPinned);
  const setInspectorOpen = useStudioStore((state) => state.setInspectorOpen);
  const density = useStudioStore((state) => state.density);
  const setDensity = useStudioStore((state) => state.setDensity);
  const theme = useStudioStore((state) => state.theme);
  const toggleTheme = useStudioStore((state) => state.toggleTheme);
  const [paletteOpen, setPaletteOpen] = useState(false);
  const agentOpen = useAgentStore((state) => state.open);
  const toggleAgent = useAgentStore((state) => state.toggle);
  const modelSettings = useAgentSettings().data;
  const modelProvider = modelSettings?.provider;
  const modelSelection = modelSettings?.selection;
  const modelHealth = modelSettings?.validation.status;
  const modelLabel = modelSelection?.model_id?.split('/').at(-1) || '选择模型';

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    document.documentElement.style.colorScheme = theme;
    document.querySelector('meta[name="theme-color"]')
      ?.setAttribute('content', theme === 'light' ? '#f2f2ee' : '#0c0d0f');
  }, [theme]);

  useEffect(() => {
    const keydown = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null;
      const typing = target?.matches('input, textarea, select, [contenteditable="true"]');
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'k') {
        event.preventDefault();
        setPaletteOpen(true);
      } else if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'j') {
        event.preventDefault();
        toggleAgent();
      } else if (!typing && event.key === '\\') {
        event.preventDefault();
        toggleInspector();
      }
    };
    window.addEventListener('keydown', keydown);
    return () => window.removeEventListener('keydown', keydown);
  }, [toggleAgent, toggleInspector]);

  useEffect(() => {
    if (typeof window.matchMedia !== 'function') return;
    const media = window.matchMedia('(max-width: 1180px)');
    const collapseForNarrow = (matches: boolean) => {
      if (matches && !inspectorPinned) setInspectorOpen(false);
    };
    collapseForNarrow(media.matches);
    const onChange = (event: MediaQueryListEvent) => collapseForNarrow(event.matches);
    media.addEventListener('change', onChange);
    return () => media.removeEventListener('change', onChange);
  }, [inspectorPinned, setInspectorOpen]);

  useEffect(() => {
    if (!inspectorPinned && !inspectorOpen) return;
    const escape = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && inspectorOpen && !inspectorPinned) setInspectorOpen(false);
    };
    window.addEventListener('keydown', escape);
    return () => window.removeEventListener('keydown', escape);
  }, [inspectorOpen, inspectorPinned, setInspectorOpen]);

  const visibleNav = NAV_ITEMS;

  return (
    <div className={`${styles.app} ${density === 'compact' ? styles.compact : ''}`}>
      <header className={styles.header}>
        <button type="button" className={styles.brand} onClick={() => onNavigate('library')} title="返回数据集库">
          <span className={styles.brandMark} aria-hidden="true">
            <span /><span />
          </span>
          <span className={styles.brandName}>LoRA Studio</span>
          {showPreview && <Badge tone="accent">设计预览</Badge>}
        </button>

        <div className={styles.projectCrumb}>
          {projectName ? (
            <>
              <span className={styles.crumbRoot}>项目</span>
              <Icon name="chevron-right" size={12} />
              <strong>{projectName}</strong>
              {projectSubtitle && <span className={styles.projectSub}>{projectSubtitle}</span>}
            </>
          ) : (
            <span className={styles.crumbMuted}>{showPreview ? '可点击的完整流程演示' : '本地数据集生产工作台'}</span>
          )}
        </div>

        <div className={styles.headerActions}>
          <button
            type="button"
            className={`${styles.agentTrigger} ${agentOpen ? styles.agentTriggerActive : ''}`}
            onClick={toggleAgent}
            title="Agent 任务助手（⌘J）"
          >
            <Icon name="sparkles" size={14} />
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
            <button
              type="button"
              className={styles.previewExit}
              onClick={() => { window.location.hash = '#/library'; }}
            >
              退出预览
            </button>
          )}
          <button type="button" className={styles.commandTrigger} onClick={() => setPaletteOpen(true)}>
            <Icon name="search" size={14} />
            <span>搜索与操作</span>
            <kbd>⌘K</kbd>
          </button>
          <span className={`${styles.serverPill} ${serverOnline ? styles.serverOn : ''}`} title={statusText}>
            <span className={styles.serverDot} />
            {serverOnline ? '打标在线' : '打标待启动'}
          </span>
          <IconButton
            icon={theme === 'dark' ? 'sun' : 'moon'}
            label={theme === 'dark' ? '切换为亮色主题' : '切换为暗色主题'}
            onClick={toggleTheme}
          />
          <IconButton
            icon={density === 'compact' ? 'list' : 'grid'}
            label={density === 'compact' ? '切换为舒适密度' : '切换为紧凑密度'}
            onClick={() => setDensity(density === 'compact' ? 'comfortable' : 'compact')}
          />
          <IconButton icon="settings" label="显示设置" active={inspectorOpen} onClick={() => setInspectorOpen(!inspectorOpen)} />
        </div>
      </header>

      <div className={`${styles.workspace} ${inspectorOpen ? styles.withInspector : ''}`}>
        <aside className={styles.rail} aria-label="流水线导航">
          <div className={styles.railGroup}>
            {visibleNav.map((item) => (
              <RailButton
                key={item.stage}
                item={item}
                active={activeStage === item.stage}
                state={navState[item.stage]}
                onClick={() => onNavigate(item.stage)}
              />
            ))}
          </div>
          <div className={styles.railFooter}>
            <span className={styles.railMeta}>LOCAL</span>
            <span className={styles.railMeta}>v0.14</span>
          </div>
        </aside>

        <main className={styles.main}>
          <div className={styles.mainContent}>{children}</div>
          {commandBar}
        </main>

        {inspectorOpen && (
          <button
            type="button"
            className={styles.inspectorScrim}
            aria-label="关闭检查器"
            onClick={() => setInspectorOpen(false)}
          />
        )}
        {inspectorOpen && (
          <aside className={`${styles.inspector} ${styles.inspectorOpen}`} aria-label={inspectorTitle}>
            <div className={styles.inspectorHeader}>
              <div>
                <span className={styles.inspectorEyebrow}>{inspectorEyebrow}</span>
                <h2>{inspectorTitle}</h2>
              </div>
              <div className={styles.inspectorHeaderActions}>
                {inspectorActions}
                <IconButton
                  icon="pin"
                  label={inspectorPinned ? '取消固定检查器' : '固定检查器'}
                  active={inspectorPinned}
                  onClick={() => setInspectorPinned(!inspectorPinned)}
                />
                <IconButton icon="close" label="收起检查器" onClick={() => setInspectorOpen(false)} />
              </div>
            </div>
            <div className={styles.inspectorBody}>{inspector}</div>
          </aside>
        )}
        {!inspectorOpen && (
          <button type="button" className={styles.inspectorHandle} onClick={() => setInspectorOpen(true)} title="打开检查器（\\）">
            <Icon name="chevron-left" size={14} />
            <span>检查器</span>
          </button>
        )}
      </div>
      <ToastHost />
      {agentOpen && (
        <Suspense fallback={null}>
          <AgentPanel projectName={projectName} stage={activeStage} />
        </Suspense>
      )}
      <CommandPalette
        open={paletteOpen}
        onClose={() => setPaletteOpen(false)}
        datasets={datasets}
        projectName={projectName}
        onNavigate={(stage) => {
          setPaletteOpen(false);
          onNavigate(stage);
        }}
        onOpenProject={(name) => {
          setPaletteOpen(false);
          onOpenProject?.(name);
        }}
      />
    </div>
  );
}

function RailButton({
  item,
  active,
  state,
  disabled,
  onClick,
}: {
  item: { stage: WorkspaceStage; label: string; icon: IconName };
  active: boolean;
  state?: StageNavState;
  disabled?: boolean;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      className={`${styles.railButton} ${active ? styles.railActive : ''} ${state?.status === 'attention' ? styles.railAttention : ''}`}
      onClick={onClick}
      disabled={disabled}
      title={item.label}
      aria-current={active ? 'page' : undefined}
    >
      <span className={styles.railIcon}><Icon name={item.icon} size={16} /></span>
      <span className={styles.railText}>{item.label}</span>
      {state?.badge !== undefined && state.badge !== 0 && (
        <span className={styles.railBadge}>{state.badge}</span>
      )}
      {state?.status === 'done' && !state.badge && (
        <span className={styles.railDone}><Icon name="check" size={12} /></span>
      )}
    </button>
  );
}

export function ShellButton({ children, onClick, icon }: { children: ReactNode; onClick: () => void; icon?: IconName }) {
  return <Button variant="ghost" icon={icon} onClick={onClick}>{children}</Button>;
}
