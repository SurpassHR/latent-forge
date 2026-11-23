import { useEffect, useMemo, useRef, useState } from 'react';
import type { DatasetSummary, WorkspaceStage } from '../api/types';
import { Icon } from './Icon';
import { Modal } from './Modal';
import { useStudioStore } from '../store/studio';
import styles from './CommandPalette.module.css';

const STAGE_COMMANDS: Array<{ stage: WorkspaceStage; label: string; keywords: string }> = [
  { stage: 'library', label: '前往数据集库', keywords: 'library gallery 数据集' },
  { stage: 'collect', label: '开始新的采集', keywords: 'collect 采集 抓取' },
  { stage: 'queue', label: '查看训练队列', keywords: 'train queue 训练 队列' },
  { stage: 'workflows', label: '查看 Agent 工作流', keywords: 'workflow agent 自动化 流程' },
  { stage: 'settings', label: 'Provider 与模型设置', keywords: 'provider model 模型 codex 设置' },
  { stage: 'curate', label: '审核当前项目', keywords: 'review curate 审核' },
  { stage: 'caption', label: '打标当前项目', keywords: 'caption 打标' },
  { stage: 'upscale', label: '放大当前项目', keywords: 'upscale comfyui 放大' },
  { stage: 'crop', label: '裁剪当前项目', keywords: 'crop 裁剪 放大图' },
  { stage: 'package', label: '组装与导出当前项目', keywords: 'package export 打包 导出' },
];

export function CommandPalette({
  open,
  onClose,
  datasets,
  projectName,
  onNavigate,
  onOpenProject,
}: {
  open: boolean;
  onClose: () => void;
  datasets: DatasetSummary[];
  projectName?: string;
  onNavigate: (stage: WorkspaceStage) => void;
  onOpenProject: (name: string) => void;
}) {
  const [query, setQuery] = useState('');
  const [activeIndex, setActiveIndex] = useState(0);
  const inputRef = useRef<HTMLInputElement>(null);
  const theme = useStudioStore((state) => state.theme);
  const toggleTheme = useStudioStore((state) => state.toggleTheme);

  const results = useMemo(() => {
    const q = query.trim().toLowerCase();
    const stageCommands = STAGE_COMMANDS.filter((command) => {
      if (!projectName && !['library', 'collect', 'queue', 'workflows', 'settings'].includes(command.stage)) return false;
      return !q || `${command.label} ${command.keywords}`.toLowerCase().includes(q);
    }).map((command) => ({ type: 'stage' as const, key: `stage-${command.stage}`, label: command.label, meta: '', run: () => onNavigate(command.stage) }));
    const themeCommand = (!q || `主题 theme ${theme}`.includes(q))
      ? [{ type: 'theme' as const, key: 'theme', label: `切换为${theme === 'dark' ? '亮色' : '暗色'}主题`, meta: '', run: toggleTheme }]
      : [];
    const projects = datasets.filter((dataset) => !q || dataset.name.toLowerCase().includes(q)).slice(0, 8)
      .map((dataset) => ({ type: 'project' as const, key: `project-${dataset.name}`, label: dataset.name, meta: `${dataset.images} 张 · ${dataset.captioned} 已打标`, run: () => onOpenProject(dataset.name) }));
    return [...stageCommands, ...themeCommand, ...projects];
  }, [datasets, onNavigate, onOpenProject, projectName, query, theme, toggleTheme]);

  useEffect(() => {
    if (open) {
      setQuery('');
      setActiveIndex(0);
      window.setTimeout(() => inputRef.current?.focus(), 0);
    }
  }, [open]);

  useEffect(() => setActiveIndex(0), [query]);

  const choose = (index: number) => {
    const result = results[index];
    if (!result) return;
    result.run();
    onClose();
  };

  return (
    <Modal open={open} onClose={onClose} title="搜索与操作">
      <div className={styles.palette}>
        <div className={styles.search}>
          <Icon name="search" size={16} />
          <input
            ref={inputRef}
            value={query}
            placeholder="搜索数据集或跳转阶段…"
            onChange={(event) => setQuery(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === 'ArrowDown') {
                event.preventDefault();
                setActiveIndex((value) => Math.min(results.length - 1, value + 1));
              } else if (event.key === 'ArrowUp') {
                event.preventDefault();
                setActiveIndex((value) => Math.max(0, value - 1));
              } else if (event.key === 'Enter') {
                event.preventDefault();
                choose(activeIndex);
              }
            }}
          />
          <kbd>ESC</kbd>
        </div>
        <div className={styles.results} role="listbox">
          {results.length === 0 && <div className={styles.noResults}>没有匹配项</div>}
          {results.map((result, index) => (
            <button
              type="button"
              role="option"
              aria-selected={index === activeIndex}
              key={result.key}
              className={`${styles.result} ${index === activeIndex ? styles.activeResult : ''}`}
              onMouseEnter={() => setActiveIndex(index)}
              onClick={() => choose(index)}
            >
              <span className={styles.resultIcon}>
                <Icon name={result.type === 'project' ? 'folder' : result.type === 'theme' ? (theme === 'dark' ? 'sun' : 'moon') : 'arrow-right'} size={14} />
              </span>
              <span>{result.label}</span>
              {result.meta && <span className={styles.meta}>{result.meta}</span>}
            </button>
          ))}
        </div>
      </div>
    </Modal>
  );
}
