import { useMemo, useRef, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { AppShell } from '../../components/AppShell';
import { Badge, Button, Checkbox, EmptyState, Field, FilterTabs, IconButton, Input, Loading, Page, PageHeader, Progress } from '@xmsthc/studio-ui';
import { Icon } from '@xmsthc/studio-ui';
import { WorkbenchCommandBar as CommandBar } from '@xmsthc/studio-ui';
import { ConfirmDialog, Modal } from '@xmsthc/studio-ui';
import { useToast } from '@xmsthc/studio-ui';
import { useDatasets, useJobs, useServerStatus } from '../../api/hooks';
import { useStudioSource } from '../../app/DataSourceContext';
import { useWorkspaceNavigate } from '../../app/useWorkspaceNavigate';
import { queryKeys } from '../../app/query';
import { formatDate, formatPercent, nextProjectStage, projectProgress, stageLabel } from '../../lib/project';
import type { DatasetSummary } from '../../api/types';
import { DatasetConfigModal } from '../../components/DatasetConfigModal';
import styles from './LibraryPage.module.css';

type LibraryFilter = 'all' | 'active' | 'review' | 'ready' | 'orphan';

const FILTERS: Array<{ id: LibraryFilter; label: string }> = [
  { id: 'all', label: '全部' },
  { id: 'active', label: '进行中' },
  { id: 'review', label: '待审核' },
  { id: 'ready', label: '可训练' },
  { id: 'orphan', label: '待恢复' },
];

export function LibraryPage() {
  const navigate = useWorkspaceNavigate();
  const datasetsQuery = useDatasets();
  const jobsQuery = useJobs();
  const serverQuery = useServerStatus();
  const source = useStudioSource();
  const client = useQueryClient();
  const { pushToast } = useToast();
  const [query, setQuery] = useState('');
  const [filter, setFilter] = useState<LibraryFilter>('all');
  const [importOpen, setImportOpen] = useState(false);
  const [importName, setImportName] = useState('');
  const [importTrigger, setImportTrigger] = useState('');
  const [importFiles, setImportFiles] = useState<File[]>([]);
  const [importing, setImporting] = useState(false);
  const [pendingProject, setPendingProject] = useState<DatasetSummary | null>(null);
  const [configProject, setConfigProject] = useState<DatasetSummary | null>(null);
  const [deleteRaw, setDeleteRaw] = useState(false);
  const folderInput = useRef<HTMLInputElement>(null);
  const zipInput = useRef<HTMLInputElement>(null);
  const datasets = datasetsQuery.data ?? [];
  const jobs = jobsQuery.data ?? [];

  const filtered = useMemo(() => {
    const term = query.trim().toLowerCase();
    return datasets.filter((dataset) => {
      if (term && !dataset.name.toLowerCase().includes(term)) return false;
      if (filter === 'active') return Boolean(dataset.live);
      if (filter === 'review') return dataset.stage_status === 'review' || jobs.some((job) => job.name === dataset.name && job.status === 'review');
      if (filter === 'ready') return dataset.built && dataset.captioned === dataset.images;
      if (filter === 'orphan') return Boolean(dataset.orphan);
      return true;
    });
  }, [datasets, filter, jobs, query]);

  const openProject = (dataset: DatasetSummary) => {
    navigate(`/project/${encodeURIComponent(dataset.name)}/${nextProjectStage(dataset)}`);
  };

  const importDataset = async () => {
    if (!importFiles.length) return;
    setImporting(true);
    try {
      const result = await source.importDataset(importFiles, importName.trim(), importTrigger.trim());
      await client.invalidateQueries({ queryKey: queryKeys.datasets });
      setImportOpen(false);
      pushToast({ message: `已导入「${result.name}」：${result.imported} 张`, tone: 'success' });
    } catch (error) {
      pushToast({ message: error instanceof Error ? error.message : '导入失败', tone: 'danger' });
    } finally {
      setImporting(false);
    }
  };

  const activeCount = datasets.filter((dataset) => dataset.live).length;
  const readyCount = datasets.filter((dataset) => dataset.built && dataset.captioned === dataset.images).length;

  return (
    <>
      <AppShell
        activeStage="library"
        serverOnline={Boolean(serverQuery.data?.running)}
        statusText="本地打标服务状态"
        navState={{
          library: { badge: datasets.length, status: 'active' },
          collect: { status: activeCount ? 'done' : 'idle' },
        }}
        datasets={datasets}
        onNavigate={(stage) => {
          if (stage === 'collect') navigate('/collect');
          else if (stage === 'library') navigate('/library');
          else if (stage === 'queue') navigate('/train');
          else if (stage === 'workflows') navigate('/workflows');
          else if (stage === 'settings') navigate('/settings');
        }}
        onOpenProject={(name) => {
          const dataset = datasets.find((item) => item.name === name);
          if (dataset) openProject(dataset);
        }}
        inspectorTitle="数据集生产台"
        inspectorEyebrow="WORKSPACE"
        inspector={
          <div className={styles.inspector}>
            <div className={styles.inspectorHero}>
              <span className={styles.heroIndex}>01—06</span>
              <h3>从原始图片到可训练数据</h3>
              <p>选中项目后，流水线只显示这个项目真正需要看的下一步。</p>
            </div>
            <div className={styles.statGrid}>
              <Stat label="数据集" value={datasets.length} />
              <Stat label="进行中" value={activeCount} tone="accent" />
              <Stat label="可训练" value={readyCount} />
              <Stat label="待恢复" value={datasets.filter((item) => item.orphan).length} tone="warn" />
            </div>
            <div className={styles.pipelineLegend}>
              <span>流水线</span>
              {['采集', '审核/裁剪', '打标', '放大', '组装'].map((label, index) => (
                <div key={label} className={styles.legendRow}>
                  <span className={styles.legendNum}>{String(index + 1).padStart(2, '0')}</span>
                  <span>{label}</span>
                </div>
              ))}
            </div>
            <div className={styles.keyboardHelp}>
              <span><kbd>⌘K</kbd> 搜索与跳转</span>
              <span><kbd>\</kbd> 开关检查器</span>
            </div>
          </div>
        }
        commandBar={
          <CommandBar
            left={<span className={styles.barMeta}>{filtered.length} / {datasets.length} 个项目</span>}
            center={<span>最近更新 {datasets[0] ? formatDate(datasets[0].mtime) : '—'}</span>}
            actions={
              <>
                <Button icon="upload" onClick={() => setImportOpen(true)}>导入数据集</Button>
                <Button variant="primary" icon="plus" onClick={() => navigate('/collect')}>新建采集</Button>
              </>
            }
          />
        }
      >
        <Page>
          <PageHeader
            kicker="LOCAL DATASET WORKSPACE"
            title="数据集库"
            description="所有采集、审核中的批次和已完成数据集都在同一张桌面。"
            actions={
              <div className={styles.headerActions}>
              <label className={styles.searchBox}>
                <Icon name="search" size={14} />
                <input value={query} onChange={(event) => setQuery(event.target.value)} placeholder="搜索项目名" />
              </label>
              <Button variant="primary" icon="plus" onClick={() => navigate('/collect')}>新建采集</Button>
              </div>
            }
          />

          <FilterTabs
            value={filter}
            label="数据集筛选"
            onChange={setFilter}
            options={FILTERS.map((option) => ({
              value: option.id,
              label: option.label,
              count: option.id === 'all' ? datasets.length : option.id === 'active' ? activeCount : option.id === 'ready' ? readyCount : option.id === 'review' ? datasets.filter((item) => item.stage_status === 'review').length : datasets.filter((item) => item.orphan).length,
            }))}
          />

          {datasetsQuery.isLoading ? (
            <Loading label="正在扫描本地数据集…" />
          ) : datasetsQuery.isError ? (
            <EmptyState icon="warning" title="无法读取数据集" action={<Button onClick={() => datasetsQuery.refetch()}>重试</Button>}>
              {datasetsQuery.error instanceof Error ? datasetsQuery.error.message : '请确认后端已启动。'}
            </EmptyState>
          ) : filtered.length === 0 ? (
            <EmptyState
              icon="library"
              title={datasets.length ? '没有匹配的项目' : '还没有数据集'}
              action={<Button onClick={() => datasets.length ? setFilter('all') : navigate('/collect')}>{datasets.length ? '清除筛选' : '开始第一次采集'}</Button>}
            >
              {datasets.length ? '换一个关键词或筛选条件。' : '从数据源抓取图片，审核、打标后就能在这里组装成 kohya 数据集。'}
            </EmptyState>
          ) : (
            <div className={styles.grid}>
              {filtered.map((dataset, index) => (
                <DatasetCard
                  key={dataset.name}
                  dataset={dataset}
                  index={index}
                  onOpen={() => openProject(dataset)}
                  onContinueReview={() => navigate(`/project/${encodeURIComponent(dataset.name)}/curate`)}
                  onDelete={() => { setDeleteRaw(false); setPendingProject(dataset); }}
                  onConfigure={() => setConfigProject(dataset)}
                />
              ))}
            </div>
          )}
        </Page>
      </AppShell>

      <Modal
        open={importOpen}
        title="导入 kohya 数据集"
        onClose={() => !importing && setImportOpen(false)}
        footer={
          <>
            <Button onClick={() => setImportOpen(false)} disabled={importing}>取消</Button>
            <Button variant="primary" onClick={importDataset} disabled={!importFiles.length || importing}>
              {importing ? '导入中…' : '导入'}
            </Button>
          </>
        }
      >
        <div className={styles.importForm}>
          <p>选择成对图片与同名 `.txt` 的文件夹，或本站导出的 `.zip`。导入后可继续裁剪、打标、放大和导出。</p>
          <div className={styles.importPick}>
            <input
              ref={folderInput}
              type="file"
              multiple
              hidden
              // React does not type webkitdirectory; the HTML attribute is still required by browsers.
              {...({ webkitdirectory: '', directory: '' } as Record<string, string>)}
              onChange={(event) => setImportFiles([...(event.target.files || [])])}
            />
            <input ref={zipInput} type="file" accept=".zip" hidden onChange={(event) => setImportFiles(event.target.files ? [event.target.files[0]] : [])} />
            <Button icon="folder" onClick={() => folderInput.current?.click()}>选择文件夹</Button>
            <Button icon="package" onClick={() => zipInput.current?.click()}>选择 .zip</Button>
            <span>{importFiles.length ? `已选择 ${importFiles.length} 个文件` : '尚未选择'}</span>
          </div>
          <Field label="数据集名" hint="留空则使用文件夹名">
            <Input value={importName} onChange={(event) => setImportName(event.target.value)} placeholder="例如 miku_v1" />
          </Field>
          <Field label="触发词" hint="可选">
            <Input value={importTrigger} onChange={(event) => setImportTrigger(event.target.value)} placeholder="例如 miku" />
          </Field>
        </div>
      </Modal>

      <ConfirmDialog
        open={Boolean(pendingProject)}
        title={`删除「${pendingProject?.name || ''}」？`}
        message="数据集目录会被删除，此操作不可恢复。"
        confirmLabel="删除数据集"
        dangerous
        onClose={() => setPendingProject(null)}
        onConfirm={async () => {
          if (!pendingProject) return;
          try {
            await source.deleteDataset(pendingProject.name, deleteRaw);
            await client.invalidateQueries({ queryKey: queryKeys.datasets });
            pushToast({ message: `已删除数据集「${pendingProject.name}」`, tone: 'success' });
          } catch (error) {
            pushToast({ message: error instanceof Error ? error.message : '删除失败', tone: 'danger' });
          } finally {
            setPendingProject(null);
          }
        }}
      >
        <Checkbox
          label="同时删除原始采集目录（已抓取图片，不可恢复）"
          checked={deleteRaw}
          onChange={(event) => setDeleteRaw(event.target.checked)}
          className={styles.deleteOption}
        />
      </ConfirmDialog>

      <DatasetConfigModal
        dataset={configProject ? { name: configProject.name, trigger: configProject.trigger } : null}
        open={Boolean(configProject)}
        onClose={() => setConfigProject(null)}
      />
    </>
  );
}

function Stat({ label, value, tone = 'default' }: { label: string; value: number; tone?: 'default' | 'accent' | 'warn' }) {
  return (
    <div className={styles.stat}>
      <span className={styles.statValue} data-tone={tone}>{value}</span>
      <span>{label}</span>
    </div>
  );
}

function DatasetCard({
  dataset,
  index,
  onOpen,
  onContinueReview,
  onDelete,
  onConfigure,
}: {
  dataset: DatasetSummary;
  index: number;
  onOpen: () => void;
  onContinueReview: () => void;
  onDelete: () => void;
  onConfigure: () => void;
}) {
  const source = useStudioSource();
  const progress = projectProgress(dataset);
  const status = dataset.orphan
    ? { label: dataset.note || '待恢复', tone: 'warn' as const }
    : dataset.live
      ? { label: dataset.stage_status === 'review' ? '待审核' : stageLabel(dataset.stage), tone: 'accent' as const }
      : dataset.built
        ? { label: dataset.captioned === dataset.images ? '可训练' : '待打标', tone: dataset.captioned === dataset.images ? 'accent' as const : 'warn' as const }
        : { label: '采集记录', tone: 'warn' as const };

  return (
    <article className={styles.card} style={{ animationDelay: `${Math.min(index, 8) * 28}ms` }}>
      <button type="button" className={styles.cover} onClick={onOpen} aria-label={`打开 ${dataset.name}`}>
        {dataset.cover ? <img src={source.thumbUrl(dataset.cover, dataset.mtime, 640)} alt="" loading="lazy" decoding="async" /> : <span className={styles.coverEmpty}><Icon name="folder" size={22} /></span>}
        <span className={styles.coverShade} />
        <span className={styles.cardIndex}>{String(index + 1).padStart(2, '0')}</span>
        <Badge tone={status.tone} dot>{status.label}</Badge>
        {dataset.live && (
          <span className={styles.coverProgress}>
            <span>{formatPercent(progress)}</span>
            <Progress value={progress} />
          </span>
        )}
      </button>
      <div className={styles.cardBody}>
        <div className={styles.cardTitleRow}>
          <h2>{dataset.name}</h2>
          <IconButton icon="arrow-right" label="打开项目" onClick={onOpen} />
        </div>
        <div className={styles.cardMeta}>
          <span>{dataset.images} 张</span>
          <span className={styles.metaDot} />
          <span>{dataset.captioned} 已打标</span>
          <span className={styles.metaDot} />
          <span>{dataset.trigger || '无触发词'}</span>
        </div>
        <div className={styles.cardFooter}>
          <span>{formatDate(dataset.mtime)}</span>
          <div className={styles.cardActions}>
            {dataset.live && dataset.stage_status === 'review' && (
              <Button size="sm" variant="accent" onClick={onContinueReview}>{dataset.parked ? '继续审核' : '立即审核'}</Button>
            )}
            {!dataset.live && !dataset.built && dataset.has_raw && (
              <Button size="sm" variant="accent" onClick={onOpen}>去审核</Button>
            )}
            {!dataset.live && dataset.built && (
              <Button size="sm" onClick={onOpen}>打开</Button>
            )}
            <IconButton icon="settings" label="数据集配置" onClick={onConfigure} />
            {dataset.built && (
              <IconButton icon="trash" label="删除数据集" onClick={onDelete} />
            )}
          </div>
        </div>
      </div>
    </article>
  );
}
