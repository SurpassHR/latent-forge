import { useMemo, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { AppShell } from '../../components/AppShell';
import { Badge, Button, Checkbox, EmptyState, Field, FilterTabs, IconButton, Input, Loading, Page, PageHeader, Progress, Select } from '@xmsthc/studio-ui';
import { Icon } from '@xmsthc/studio-ui';
import { WorkbenchCommandBar as CommandBar } from '@xmsthc/studio-ui';
import { ConfirmDialog, Modal } from '@xmsthc/studio-ui';
import { useToast } from '@xmsthc/studio-ui';
import { useDatasets, useJobs, useSchemes, useServerStatus } from '../../api/hooks';
import { datasetNameError, uniqueDatasetName } from '../../lib/names';
import { useStudioSource } from '../../app/DataSourceContext';
import { useWorkspaceNavigate } from '../../app/useWorkspaceNavigate';
import { workspaceStagePath } from '../../app/workspaceRoutes';
import { queryKeys } from '../../app/query';
import { formatDate, formatPercent, nextProjectStage, projectProgress, stageLabel } from '../../lib/project';
import type { DatasetSummary, JobSummary } from '../../api/types';
import { DatasetConfigModal } from '../../components/DatasetConfigModal';
import { ImportPicker } from '../../components/ImportPicker';
import { Thumbnail } from '../../components/Thumbnail';
import { collectSeriesOptions, SeriesField, seriesNameError } from '../../components/SeriesField';
import styles from './LibraryPage.module.css';

type LibraryFilter = 'all' | 'active' | 'review' | 'ready' | 'orphan';

const FILTERS: Array<{ id: LibraryFilter; label: string }> = [
  { id: 'all', label: '全部' },
  { id: 'active', label: '进行中' },
  { id: 'review', label: '待审核' },
  { id: 'ready', label: '可训练' },
  { id: 'orphan', label: '待恢复' },
];

function isRawOnlyDataset(dataset: DatasetSummary): boolean {
  return !dataset.built && !dataset.empty && dataset.type !== 'i2i' && Boolean(dataset.has_raw);
}

function canDeleteDataset(dataset: DatasetSummary): boolean {
  return Boolean(dataset.built || dataset.empty || dataset.type === 'i2i' || isRawOnlyDataset(dataset));
}

function isReviewDataset(dataset: DatasetSummary, jobs: JobSummary[]): boolean {
  return dataset.stage_status === 'review'
    || jobs.some((job) => job.name === dataset.name && job.status === 'review');
}

export function LibraryPage() {
  const navigate = useWorkspaceNavigate();
  const datasetsQuery = useDatasets();
  const jobsQuery = useJobs();
  const serverQuery = useServerStatus();
  const schemesQuery = useSchemes();
  const source = useStudioSource();
  const client = useQueryClient();
  const { pushToast } = useToast();
  const [query, setQuery] = useState('');
  const [filter, setFilter] = useState<LibraryFilter>('all');
  const [importOpen, setImportOpen] = useState(false);
  const [importName, setImportName] = useState('');
  const [importTrigger, setImportTrigger] = useState('');
  const [importSeries, setImportSeries] = useState('');
  const [importFiles, setImportFiles] = useState<File[]>([]);
  const [importing, setImporting] = useState(false);
  const [i2iOpen, setI2iOpen] = useState(false);
  const [newType, setNewType] = useState<'t2i' | 'i2i'>('t2i');
  const [i2iName, setI2iName] = useState('');
  const [i2iTrigger, setI2iTrigger] = useState('');
  const [i2iScheme, setI2iScheme] = useState('anime_character');
  const [i2iSeries, setI2iSeries] = useState('');
  const [i2iInstruction, setI2iInstruction] = useState('');
  const [creatingI2i, setCreatingI2i] = useState(false);
  const [pendingProject, setPendingProject] = useState<DatasetSummary | null>(null);
  const [configProject, setConfigProject] = useState<DatasetSummary | null>(null);
  const [deleteRaw, setDeleteRaw] = useState(false);
  const [deleteError, setDeleteError] = useState<string | null>(null);
  const [deleteBusy, setDeleteBusy] = useState(false);
  const [selectedNames, setSelectedNames] = useState<string[]>([]);
  const [bulkDeleteOpen, setBulkDeleteOpen] = useState(false);
  const [bulkDeleteRaw, setBulkDeleteRaw] = useState(false);
  const [bulkBusy, setBulkBusy] = useState(false);
  const [mergeOpen, setMergeOpen] = useState(false);
  const [mergeName, setMergeName] = useState('');
  const [mergeTrigger, setMergeTrigger] = useState('');
  const [mergeBusy, setMergeBusy] = useState(false);
  const [mergeError, setMergeError] = useState<string | null>(null);
  const [mergeOverwrite, setMergeOverwrite] = useState(false);
  const [mergeDeleteSources, setMergeDeleteSources] = useState(true);
  const [createError, setCreateError] = useState<string | null>(null);
  const [collapsedSeries, setCollapsedSeries] = useState<string[]>([]);
  const configDataset = useMemo(() => (configProject ? {
    name: configProject.name, trigger: configProject.trigger,
    scheme: configProject.scheme,
    series: configProject.series,
    type: configProject.type, edit_instruction: configProject.edit_instruction,
    caption_mode: configProject.i2i?.caption_mode,
  } : null), [configProject]);
  const datasets = datasetsQuery.data ?? [];
  const jobs = jobsQuery.data ?? [];
  const seriesOptions = useMemo(() => collectSeriesOptions(datasets), [datasets]);
  const selectedDatasets = datasets.filter((dataset) => selectedNames.includes(dataset.name));
  const selectedTypes = new Set(selectedDatasets.map((dataset) => dataset.type || 't2i'));
  const canMerge = selectedDatasets.length >= 2
    && selectedDatasets.every((dataset) => dataset.built)
    && selectedTypes.size === 1;
  const canBulkDelete = selectedDatasets.length > 0
    && selectedDatasets.every(canDeleteDataset);
  const selectedRawOnly = selectedDatasets.filter(isRawOnlyDataset);
  const selectedReview = selectedRawOnly.filter((dataset) => isReviewDataset(dataset, jobs));
  const bulkUsesDatasetDelete = selectedDatasets.some((dataset) => !isRawOnlyDataset(dataset));
  const selectedRunning = selectedDatasets.filter((dataset) => (
    (dataset.live && dataset.stage_status !== 'review') || jobs.some((job) => (
      job.name === dataset.name && (job.status === 'queued' || job.status === 'running')
    ))
  ));
  const pendingRawOnly = pendingProject ? isRawOnlyDataset(pendingProject) : false;
  const pendingReview = pendingProject && pendingRawOnly
    ? isReviewDataset(pendingProject, jobs)
    : false;
  const nameTaken = (value: string) => datasets.some((dataset) => dataset.name === value);
  const mergeTarget = datasets.find((dataset) => dataset.name === mergeName.trim()) ?? null;
  const canOverwriteTarget = Boolean(mergeTarget?.built);
  const mergeNameIssue = mergeError ?? (mergeTarget
    ? canOverwriteTarget
      ? (mergeOverwrite ? null : `已有同名数据集「${mergeTarget.name}」，换一个名字或勾选覆盖`)
      : '这个名字被一个未组装的采集占用，换一个名字'
    : datasetNameError(mergeName, nameTaken));
  const newNameIssue = createError ?? datasetNameError(i2iName, nameTaken);
  const i2iSeriesError = seriesNameError(i2iSeries);
  const importSeriesError = seriesNameError(importSeries);

  const filtered = useMemo(() => {
    const term = query.trim().toLowerCase();
    return datasets.filter((dataset) => {
      if (term && !dataset.name.toLowerCase().includes(term)
          && !(dataset.series || '').toLowerCase().includes(term)) return false;
      if (filter === 'active') return Boolean(dataset.live);
      if (filter === 'review') return dataset.stage_status === 'review' || jobs.some((job) => job.name === dataset.name && job.status === 'review');
      if (filter === 'ready') return dataset.built && dataset.captioned === dataset.images;
      if (filter === 'orphan') return Boolean(dataset.orphan);
      return true;
    });
  }, [datasets, filter, jobs, query]);

  const grouped = useMemo(() => {
    const bySeries = new Map<string, DatasetSummary[]>();
    const ungrouped: DatasetSummary[] = [];
    for (const dataset of filtered) {
      const series = dataset.series?.trim() || '';
      if (!series) {
        ungrouped.push(dataset);
        continue;
      }
      const bucket = bySeries.get(series);
      if (bucket) bucket.push(dataset);
      else bySeries.set(series, [dataset]);
    }
    return {
      series: [...bySeries.entries()].map(([name, items]) => ({ name, items })),
      ungrouped,
    };
  }, [filtered]);

  const indexByName = useMemo(
    () => new Map(filtered.map((dataset, index) => [dataset.name, index])),
    [filtered],
  );

  const openProject = (dataset: DatasetSummary) => {
    navigate(`/project/${encodeURIComponent(dataset.name)}/${nextProjectStage(dataset)}`);
  };

  const toggleSelect = (name: string) => {
    setSelectedNames((current) => current.includes(name)
      ? current.filter((item) => item !== name)
      : [...current, name]);
  };

  const openMerge = () => {
    if (!canMerge) return;
    const triggers = new Set(selectedDatasets.map((dataset) => dataset.trigger).filter(Boolean));
    const stamp = new Date().toISOString().slice(0, 16).replace(/[-:T]/g, '');
    setMergeName(uniqueDatasetName(`merged_${stamp}`, nameTaken));
    setMergeTrigger(triggers.size === 1 ? [...triggers][0] : '');
    setMergeError(null);
    setMergeOverwrite(false);
    setMergeDeleteSources(true);
    setMergeOpen(true);
  };

  const mergeSelected = async () => {
    const name = mergeName.trim();
    if (!name || !canMerge || mergeBusy || mergeNameIssue) return;
    setMergeBusy(true);
    setMergeError(null);
    try {
      const result = await source.mergeDatasets({
        names: selectedDatasets.map((dataset) => dataset.name),
        name,
        trigger: mergeTrigger.trim(),
        overwrite: mergeOverwrite && canOverwriteTarget,
        delete_sources: mergeDeleteSources,
      });
      await client.invalidateQueries({ queryKey: queryKeys.datasets });
      setMergeOpen(false);
      setMergeOverwrite(false);
      setSelectedNames([]);
      setFilter('all');
      const removed = result.deleted_sources?.length ?? 0;
      pushToast({
        message: `已合并为「${result.name}」：${result.images} 张`
          + (removed ? `，已删除 ${removed} 个源数据集` : ''),
        tone: 'success',
      });
    } catch (error) {
      const message = error instanceof Error ? error.message : '合并数据集失败';
      setMergeError(message);
      pushToast({ message, tone: 'danger' });
    } finally {
      setMergeBusy(false);
    }
  };

  const bulkDeleteSelected = async () => {
    if (!selectedNames.length || bulkBusy) return;
    setBulkBusy(true);
    try {
      const cancelReview = selectedReview.length > 0;
      const result = cancelReview
        ? await source.bulkDeleteDatasets(selectedNames, bulkDeleteRaw, true)
        : await source.bulkDeleteDatasets(selectedNames, bulkDeleteRaw);
      await Promise.all([
        client.invalidateQueries({ queryKey: queryKeys.datasets }),
        client.invalidateQueries({ queryKey: queryKeys.jobs }),
      ]);
      setBulkDeleteOpen(false);
      setSelectedNames(result.failed.map((item) => item.name));
      if (result.failed.length) {
        const details = result.failed.map((item) => `${item.name}：${item.error}`).join('；');
        pushToast({
          message: `已删除 ${result.deleted.length} 个，失败 ${result.failed.length} 个：${details}`,
          tone: 'danger',
        });
      } else {
        pushToast({ message: `已删除 ${result.deleted.length} 个数据集`, tone: 'success' });
      }
    } catch (error) {
      pushToast({ message: error instanceof Error ? error.message : '批量删除失败', tone: 'danger' });
    } finally {
      setBulkBusy(false);
    }
  };

  const openDelete = (dataset: DatasetSummary) => {
    setDeleteRaw(false);
    setDeleteError(null);
    setPendingProject(dataset);
  };

  const closeDelete = () => {
    if (deleteBusy) return;
    setPendingProject(null);
    setDeleteError(null);
  };

  const confirmDelete = async () => {
    if (!pendingProject || deleteBusy) return;
    const dataset = pendingProject;
    const rawOnly = isRawOnlyDataset(dataset);
    const review = rawOnly && isReviewDataset(dataset, jobs);
    setDeleteBusy(true);
    setDeleteError(null);
    try {
      if (rawOnly) {
        if (review) await source.discardRaw(dataset.name, true);
        else await source.discardRaw(dataset.name);
      } else {
        await source.deleteDataset(dataset.name, deleteRaw);
      }
      await Promise.all([
        client.invalidateQueries({ queryKey: queryKeys.datasets }),
        client.invalidateQueries({ queryKey: queryKeys.jobs }),
      ]);
      setSelectedNames((current) => current.filter((name) => name !== dataset.name));
      pushToast({
        message: rawOnly
          ? (review
            ? `已放弃审核并删除「${dataset.name}」的原始采集`
            : `已删除「${dataset.name}」的原始采集`)
          : `已删除数据集「${dataset.name}」`,
        tone: 'success',
      });
      setPendingProject(null);
    } catch (error) {
      const message = error instanceof Error ? error.message : (rawOnly ? '删除原始采集失败' : '删除失败');
      setDeleteError(message);
      pushToast({ message, tone: 'danger' });
    } finally {
      setDeleteBusy(false);
    }
  };

  const importDataset = async () => {
    if (!importFiles.length || importSeriesError) return;
    setImporting(true);
    try {
      const result = await source.importDataset(
        importFiles, importName.trim(), importTrigger.trim(), importSeries.trim(),
      );
      await client.invalidateQueries({ queryKey: queryKeys.datasets });
      setImportOpen(false);
      setImportSeries('');
      pushToast({ message: `已导入「${result.name}」：${result.imported} 张`, tone: 'success' });
    } catch (error) {
      pushToast({ message: error instanceof Error ? error.message : '导入失败', tone: 'danger' });
    } finally {
      setImporting(false);
    }
  };

  const createI2i = async () => {
    const name = i2iName.trim();
    if (!name || creatingI2i || newNameIssue || i2iSeriesError) return;
    setCreatingI2i(true);
    setCreateError(null);
    try {
      if (newType === 't2i') {
        await source.createT2iDataset({
          name,
          trigger: i2iTrigger.trim(),
          scheme: i2iScheme,
          series: i2iSeries.trim(),
        });
      } else {
        await source.createI2iDataset({
          name,
          trigger: i2iTrigger.trim(),
          scheme: i2iScheme,
          series: i2iSeries.trim(),
          edit_instruction: i2iInstruction.trim(),
        });
      }
      await client.invalidateQueries({ queryKey: queryKeys.datasets });
      setI2iOpen(false);
      setI2iName(''); setI2iTrigger(''); setI2iInstruction('');
      setI2iSeries('');
      setI2iScheme(schemesQuery.data?.default || 'anime_character');
      pushToast({ message: `已创建${newType === 't2i' ? ' t2i' : ' i2i'} 数据集「${name}」`, tone: 'success' });
      navigate(`/project/${encodeURIComponent(name)}/${newType === 't2i' ? 'start' : 'pairs'}`);
    } catch (error) {
      const message = error instanceof Error ? error.message : '创建失败';
      setCreateError(message);
      pushToast({ message, tone: 'danger' });
    } finally {
      setCreatingI2i(false);
    }
  };

  const openNew = () => {
    setNewType('t2i');
    setI2iName(''); setI2iTrigger(''); setI2iInstruction('');
    setI2iSeries('');
    setI2iScheme(schemesQuery.data?.default || 'anime_character');
    setCreateError(null);
    setI2iOpen(true);
  };

  const toggleSeries = (series: string) => {
    setCollapsedSeries((current) => current.includes(series)
      ? current.filter((item) => item !== series)
      : [...current, series]);
  };

  const renderCard = (dataset: DatasetSummary) => (
    <DatasetCard
      key={dataset.name}
      dataset={dataset}
      index={indexByName.get(dataset.name) ?? 0}
      selected={selectedNames.includes(dataset.name)}
      selectionMode={selectedNames.length > 0}
      onToggleSelect={() => toggleSelect(dataset.name)}
      onOpen={() => openProject(dataset)}
      onContinueReview={() => navigate(`/project/${encodeURIComponent(dataset.name)}/curate`)}
      onDelete={() => openDelete(dataset)}
      onConfigure={() => setConfigProject(dataset)}
    />
  );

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
        onNavigate={(stage) => navigate(workspaceStagePath(stage))}
        onOpenProject={(name) => {
          const dataset = datasets.find((item) => item.name === name);
          if (dataset) openProject(dataset);
        }}
        commandBar={
          <CommandBar
            left={<span className={styles.barMeta}>{selectedNames.length ? `已选 ${selectedNames.length} / ${datasets.length}` : `${filtered.length} / ${datasets.length} 个项目`}</span>}
            center={<span>{selectedNames.length
              ? canMerge ? `可合并 ${selectedNames.length} 个同类型数据集` : '合并需要至少两个同类型且已组装的数据集'
              : `最近更新 ${datasets[0] ? formatDate(datasets[0].mtime) : '—'}`}</span>}
            actions={
              selectedNames.length ? (
                <>
                  <Button variant="quiet" onClick={() => setSelectedNames([])}>取消选择</Button>
                  <Button icon="package" onClick={openMerge} disabled={!canMerge} title={canMerge ? undefined : '只能合并同类型、已组装的数据集'}>合并所选</Button>
                  <Button variant="danger" icon="trash" onClick={() => { setBulkDeleteRaw(false); setBulkDeleteOpen(true); }} disabled={!canBulkDelete} title={canBulkDelete ? undefined : '所选项目中有无法删除的条目'}>删除所选</Button>
                </>
              ) : (
                <>
                  <Button icon="check" onClick={() => setSelectedNames(filtered.map((dataset) => dataset.name))} disabled={!filtered.length}>全选</Button>
                  <Button variant="primary" icon="plus" onClick={openNew}>新建</Button>
                </>
              )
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
                  <input value={query} onChange={(event) => setQuery(event.target.value)} placeholder="搜索项目名或系列名" />
                </label>
                <Button icon="upload" onClick={() => { setImportSeries(''); setImportOpen(true); }}>导入 kohya</Button>
                <Button variant="primary" icon="plus" onClick={openNew}>新建</Button>
              </div>
            }
          />

          <FilterTabs
            value={filter}
            label="数据集筛选"
            onChange={(value) => { setFilter(value); setSelectedNames([]); }}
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
            <div className={styles.libraryGroups}>
              {grouped.series.map((group, groupIndex) => {
                const collapsed = collapsedSeries.includes(group.name);
                const panelId = `series-panel-${groupIndex}`;
                const titleId = `series-title-${groupIndex}`;
                return (
                  <section key={group.name} className={styles.seriesSection} aria-labelledby={titleId}>
                    <button
                      type="button"
                      className={styles.seriesHeader}
                      onClick={() => toggleSeries(group.name)}
                      aria-expanded={!collapsed}
                      aria-controls={panelId}
                      aria-label={`${group.name} 系列目录，${group.items.length} 个数据集，${seriesStatusSummary(group.items, jobs)}，${collapsed ? '已收起' : '已展开'}`}
                    >
                      <span className={`${styles.seriesChevron} ${collapsed ? '' : styles.seriesChevronOpen}`}>
                        <Icon name="chevron-right" size={14} />
                      </span>
                      <span className={styles.seriesFolder}><Icon name="folder" size={16} /></span>
                      <span id={titleId} className={styles.seriesName}>{group.name}</span>
                      <span className={styles.seriesCount}>{group.items.length} 个数据集</span>
                      <span className={styles.seriesSummary}>{seriesStatusSummary(group.items, jobs)}</span>
                    </button>
                    <div id={panelId} className={styles.seriesBody} hidden={collapsed}>
                      <div className={styles.grid}>{group.items.map(renderCard)}</div>
                    </div>
                  </section>
                );
              })}
              {grouped.ungrouped.length > 0 && (
                grouped.series.length > 0 ? (
                  <section className={styles.ungroupedSection} aria-label="未分组数据集">
                    <div className={styles.ungroupedHeader}>
                      <span className={styles.seriesFolder}><Icon name="folder" size={15} /></span>
                      <span className={styles.seriesName}>未分组</span>
                      <span className={styles.seriesCount}>{grouped.ungrouped.length} 个数据集</span>
                    </div>
                    <div className={styles.grid}>{grouped.ungrouped.map(renderCard)}</div>
                  </section>
                ) : (
                  <div className={styles.grid}>{grouped.ungrouped.map(renderCard)}</div>
                )
              )}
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
            <Button variant="primary" onClick={importDataset} disabled={!importFiles.length || importing || Boolean(importSeriesError)}>
              {importing ? '导入中…' : '导入'}
            </Button>
          </>
        }
      >
        <div className={styles.importForm}>
          <p>选择成对图片与同名 `.txt` 的文件夹，或本站导出的 `.zip`。导入后可继续裁剪、打标、放大和导出。</p>
          <ImportPicker files={importFiles} onChange={setImportFiles} />
          <Field label="数据集名" hint="留空则使用文件夹名">
            <Input value={importName} onChange={(event) => setImportName(event.target.value)} placeholder="例如 miku_v1" />
          </Field>
          <Field label="触发词" hint="可选">
            <Input value={importTrigger} onChange={(event) => setImportTrigger(event.target.value)} placeholder="例如 miku" />
          </Field>
          <SeriesField value={importSeries} onChange={setImportSeries} options={seriesOptions} />
        </div>
      </Modal>

      <Modal
        open={i2iOpen}
        title="新建数据集"
        onClose={() => !creatingI2i && setI2iOpen(false)}
        footer={
          <>
            <Button onClick={() => setI2iOpen(false)} disabled={creatingI2i}>取消</Button>
            <Button variant="primary" icon="check" onClick={() => void createI2i()} disabled={!i2iName.trim() || creatingI2i || Boolean(newNameIssue) || Boolean(i2iSeriesError)}>
              {creatingI2i ? '创建中…' : (newType === 't2i' ? '创建并开始' : '创建并去配对')}
            </Button>
          </>
        }
      >
        <div className={styles.importForm}>
          <div className={styles.typeRow}>
            <Button variant={newType === 't2i' ? 'primary' : 'ghost'} onClick={() => setNewType('t2i')}>T2I · 文生图</Button>
            <Button variant={newType === 'i2i' ? 'primary' : 'ghost'} onClick={() => setNewType('i2i')}>I2I · start/end 配对</Button>
          </div>
          <p className={styles.typeText}>
            先创建空数据集；创建后进入数据集页面，采集和导入都可以随时自由选择。
          </p>
          <Field label="数据集名" error={newNameIssue}>
            <Input
              value={i2iName}
              onChange={(event) => { setI2iName(event.target.value); setCreateError(null); }}
              placeholder={newType === 'i2i' ? '例如 a2r_v4' : '例如 miku_v1'}
            />
          </Field>
          <Field label="触发词" hint="可选；写入 caption 开头">
            <Input value={i2iTrigger} onChange={(event) => setI2iTrigger(event.target.value)} placeholder="例如 a2r" />
          </Field>
          <Field label="训练 scheme" hint="决定 caption 省略什么与建议步数">
            <Select value={i2iScheme} onChange={(event) => setI2iScheme(event.target.value)}>
              {(schemesQuery.data?.schemes ?? []).map((item) => (
                <option key={item.id} value={item.id}>{item.label}</option>
              ))}
            </Select>
          </Field>
          <SeriesField value={i2iSeries} onChange={setI2iSeries} options={seriesOptions} />
          {newType === 'i2i' && (
            <Field label="Edit 指令" hint="只用于 Fizgig 预览，不写入 caption；留空则用第一张 end caption">
              <Input value={i2iInstruction} onChange={(event) => setI2iInstruction(event.target.value)} placeholder="例如 turn this into a photorealistic photo" />
            </Field>
          )}
          <p className={styles.typeText}>Caption 模式不需要在创建时选择；进入「打标」阶段后再选。</p>
        </div>
      </Modal>

      <Modal
        open={mergeOpen}
        title="合并数据集"
        onClose={() => !mergeBusy && setMergeOpen(false)}
        footer={(
          <>
            <Button onClick={() => setMergeOpen(false)} disabled={mergeBusy}>取消</Button>
            <Button variant="primary" icon="package" onClick={() => void mergeSelected()} disabled={mergeBusy || !mergeName.trim() || !canMerge || Boolean(mergeNameIssue)}>
              {mergeBusy ? '合并中…' : '创建合并数据集'}
            </Button>
          </>
        )}
      >
        <div className={styles.importForm}>
          <p>只合并已经组装完成、且类型相同的数据集；勾选覆盖时，同名数据集会被合并结果替换。</p>
          <div className={styles.mergeList}>
            {selectedDatasets.map((dataset) => (
              <div key={dataset.name}><strong>{dataset.name}</strong><span>{dataset.images} {dataset.type === 'i2i' ? '对' : '张'} · {dataset.type === 'i2i' ? 'I2I' : 'T2I'}</span></div>
            ))}
          </div>
          <Field label="新数据集名" error={mergeNameIssue}>
            <Input
              value={mergeName}
              onChange={(event) => {
                setMergeName(event.target.value);
                setMergeError(null);
                setMergeOverwrite(false);
              }}
              placeholder="例如 combined_v1"
            />
          </Field>
          {canOverwriteTarget && (
            <div className={styles.mergeOverwrite}>
              <Checkbox
                label={`覆盖已有数据集「${mergeTarget?.name}」`}
                checked={mergeOverwrite}
                onChange={(event) => setMergeOverwrite(event.target.checked)}
              />
              <p>会先删除它当前的组装结果，再写入合并结果；原始采集目录不会被删除。</p>
            </div>
          )}
          <Field label="触发词" hint="留空则沿用共同的触发词；不会改写已有 caption">
            <Input value={mergeTrigger} onChange={(event) => setMergeTrigger(event.target.value)} placeholder="可选" />
          </Field>
          <div className={styles.mergeOverwrite}>
            <Checkbox
              label="合并后删除源数据集"
              checked={mergeDeleteSources}
              onChange={(event) => setMergeDeleteSources(event.target.checked)}
            />
            <p>
              连同它们的原始采集目录一起删除（不可恢复）；合并结果已经包含全部图片与 caption。
              覆盖同名数据集时，作为目标的那一个会保留。
            </p>
          </div>
        </div>
      </Modal>

      <ConfirmDialog
        open={bulkDeleteOpen}
        title={`删除 ${selectedNames.length} 个数据集？`}
        message={(
          <>
            <span>将删除：{selectedDatasets.map((dataset) => dataset.name).join('、')}。此操作不可恢复。</span>
            {selectedRawOnly.length > 0 && (
              <span className={styles.deleteHint}>
                其中 {selectedRawOnly.length} 个未组装采集会直接删除原始采集目录和记录，不可恢复。
              </span>
            )}
            {selectedReview.length > 0 && (
              <span className={styles.deleteHint}>
                其中 {selectedReview.length} 个待审核任务会先放弃本轮审核，再丢弃原始采集目录和记录，不可恢复。
              </span>
            )}
            {selectedRunning.length > 0 && (
              <span className={styles.deleteHint}>
                运行中的 {selectedRunning.length} 个任务不会被强制停止；它们会保留并报告失败原因。
              </span>
            )}
          </>
        )}
        confirmLabel={bulkBusy ? '删除中…' : '批量删除'}
        dangerous
        onClose={() => !bulkBusy && setBulkDeleteOpen(false)}
        onConfirm={() => void bulkDeleteSelected()}
      >
        {bulkUsesDatasetDelete && (
          <Checkbox
            label="同时删除这些数据集的原始采集目录（不可恢复）"
            checked={bulkDeleteRaw}
            onChange={(event) => setBulkDeleteRaw(event.target.checked)}
            className={styles.deleteOption}
          />
        )}
      </ConfirmDialog>

      <ConfirmDialog
        open={Boolean(pendingProject)}
        title={pendingRawOnly
          ? (pendingReview
            ? `放弃审核并删除「${pendingProject?.name || ''}」？`
            : `删除「${pendingProject?.name || ''}」的原始采集？`)
          : `删除「${pendingProject?.name || ''}」？`}
        message={pendingRawOnly
          ? (pendingReview
            ? '会先放弃本轮审核任务，再丢弃原始采集目录和记录，不可恢复。'
            : '会删除原始采集目录和记录，不可恢复。')
          : '数据集目录会被删除，此操作不可恢复。'}
        confirmLabel={deleteBusy
          ? '删除中…'
          : (pendingRawOnly ? (pendingReview ? '放弃审核并删除' : '删除原始采集') : '删除数据集')}
        dangerous
        onClose={closeDelete}
        onConfirm={() => void confirmDelete()}
      >
        {!pendingRawOnly && (
          <Checkbox
            label="同时删除原始采集目录（已抓取图片，不可恢复）"
            checked={deleteRaw}
            onChange={(event) => setDeleteRaw(event.target.checked)}
            className={styles.deleteOption}
          />
        )}
        {deleteError && <p className={styles.deleteError} role="alert">{deleteError}</p>}
      </ConfirmDialog>

      <DatasetConfigModal
        dataset={configDataset}
        open={Boolean(configProject)}
        onClose={() => setConfigProject(null)}
        onSaved={(result) => {
          if (result.renamed && configProject) {
            setSelectedNames((current) => current.map((name) => (
              name === configProject.name ? result.name : name
            )));
          }
        }}
      />
    </>
  );
}

function seriesStatusSummary(items: DatasetSummary[], jobs: JobSummary[]): string {
  const review = items.filter((dataset) => dataset.stage_status === 'review'
    || jobs.some((job) => job.name === dataset.name && job.status === 'review')).length;
  const active = items.filter((dataset) => dataset.live).length;
  const running = Math.max(0, active - review);
  const ready = items.filter((dataset) => dataset.built && dataset.captioned === dataset.images).length;
  const orphan = items.filter((dataset) => dataset.orphan).length;
  const parts: string[] = [];
  if (review) parts.push(`${review} 待审核`);
  if (running) parts.push(`${running} 进行中`);
  if (ready) parts.push(`${ready} 可训练`);
  if (orphan) parts.push(`${orphan} 待恢复`);
  return parts.join(' · ') || '待整理';
}

function DatasetCard({
  dataset,
  index,
  selected,
  selectionMode,
  onToggleSelect,
  onOpen,
  onContinueReview,
  onDelete,
  onConfigure,
}: {
  dataset: DatasetSummary;
  index: number;
  selected: boolean;
  selectionMode: boolean;
  onToggleSelect: () => void;
  onOpen: () => void;
  onContinueReview: () => void;
  onDelete: () => void;
  onConfigure: () => void;
}) {
  const source = useStudioSource();
  const progress = projectProgress(dataset);
  const i2i = dataset.i2i;
  const i2iPairs = i2i?.pairs.length ?? 0;
  const i2iStage = !i2iPairs || !i2i?.finalized ? 'pairs'
    : (i2i.sides.end.captioned < i2iPairs ? 'caption' : 'package');
  const status = dataset.type === 'i2i'
    ? dataset.built
      ? { label: '可训练', tone: 'accent' as const }
      : i2iStage === 'pairs'
        ? { label: i2iPairs > 0 ? '待完成配对' : '待配对', tone: 'warn' as const }
        : i2iStage === 'caption'
          ? { label: '待打标', tone: 'warn' as const }
          : { label: '待组装', tone: 'accent' as const }
    : dataset.empty
      ? { label: '待采集 / 导入', tone: 'warn' as const }
      : dataset.orphan
    ? { label: dataset.note || '待恢复', tone: 'warn' as const }
    : dataset.live
      ? { label: dataset.stage_status === 'review' ? '待审核' : stageLabel(dataset.stage), tone: 'accent' as const }
      : dataset.built
        ? (dataset.needs_rebuild || dataset.pending_count
          ? { label: '需重建 / 同步', tone: 'warn' as const }
          : { label: dataset.captioned === dataset.images ? '可训练' : '待打标', tone: dataset.captioned === dataset.images ? 'accent' as const : 'warn' as const })
        : dataset.reviewed && dataset.has_raw
          ? { label: '待放大', tone: 'accent' as const }
        : { label: '采集记录', tone: 'warn' as const };

  return (
    <article aria-label={`数据集 ${dataset.name}`} className={`${styles.card} ${selected ? styles.cardSelected : ''}`} style={{ animationDelay: `${Math.min(index, 8) * 28}ms` }}>
      <button
        type="button"
        className={styles.selectBox}
        aria-label={selected ? `取消选择 ${dataset.name}` : `选择 ${dataset.name}`}
        aria-pressed={selected}
        onClick={onToggleSelect}
      >
        {selected ? <Icon name="check" size={12} /> : null}
      </button>
      <button
        type="button"
        className={styles.cover}
        onClick={selectionMode ? onToggleSelect : onOpen}
        aria-label={selectionMode ? `${selected ? '取消选择' : '选择'} ${dataset.name} 封面` : `打开 ${dataset.name}`}
      >
        {dataset.cover
          ? <Thumbnail src={dataset.cover} thumb={source.thumbUrl(dataset.cover, dataset.mtime, 640)} copySrc={dataset.cover} alt="" fit="cover" />
          : <span className={styles.coverEmpty}><Icon name="folder" size={22} /></span>}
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
          <h2>{dataset.name}{dataset.type === 'i2i' && <Badge>I2I</Badge>}</h2>
          <IconButton icon="arrow-right" label="打开项目" onClick={onOpen} />
        </div>
        <div className={styles.cardMeta}>
          <span>{dataset.images} {dataset.type === 'i2i' ? '对' : '张'}</span>
          <span className={styles.metaDot} />
          <span>{dataset.captioned} 已打标</span>
          <span className={styles.metaDot} />
          <span>{dataset.trigger || '无触发词'}</span>
        </div>
        <div className={styles.cardFooter}>
          <span>{formatDate(dataset.mtime)}</span>
          <div className={styles.cardActions}>
            {dataset.type === 'i2i' && !dataset.built && (
              <Button size="sm" variant="accent" onClick={onOpen}>{i2iStage === 'pairs' ? (i2iPairs > 0 ? '完成配对' : '去配对') : i2iStage === 'caption' ? '去打标' : '去组装'}</Button>
            )}
            {dataset.type !== 'i2i' && dataset.empty && (
              <Button size="sm" variant="accent" onClick={onOpen}>开始</Button>
            )}
            {!dataset.empty && dataset.live && dataset.stage_status === 'review' && (
              <Button size="sm" variant="accent" onClick={onContinueReview}>{dataset.parked ? '继续审核' : '立即审核'}</Button>
            )}
            {dataset.type !== 'i2i' && !dataset.empty && !dataset.live && !dataset.built && dataset.has_raw && (
              <Button size="sm" variant="accent" onClick={onOpen}>去审核</Button>
            )}
            {!dataset.live && dataset.built && (
              <Button size="sm" onClick={onOpen}>打开</Button>
            )}
            <IconButton icon="settings" label="数据集配置" onClick={onConfigure} />
            {canDeleteDataset(dataset) && (
              <IconButton icon="trash" label="删除数据集" onClick={onDelete} />
            )}
          </div>
        </div>
      </div>
    </article>
  );
}
