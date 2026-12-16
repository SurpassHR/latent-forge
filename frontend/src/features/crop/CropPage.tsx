import { useEffect, useState } from 'react';
import { useParams } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import type { CropItem } from '../../api/types';
import { useJobs, usePresets } from '../../api/hooks';
import { useStudioSource } from '../../app/DataSourceContext';
import { useWorkspaceNavigate } from '../../app/useWorkspaceNavigate';
import { queryKeys } from '../../app/query';
import { ProjectWorkspace } from '../../app/ProjectWorkspace';
import { Badge, Button, EmptyState, Loading, Page, PageHeader, Select } from '@xmsthc/studio-ui';
import { Icon } from '@xmsthc/studio-ui';
import { WorkbenchCommandBar as CommandBar } from '@xmsthc/studio-ui';
import { useToast } from '@xmsthc/studio-ui';
import { CropCanvas } from '../../components/CropCanvas';
import { Thumbnail } from '../../components/Thumbnail';
import { useStudioStore } from '../../store/studio';
import {
  aspectOfBox,
  bucketFit,
  CROP_ASPECT_GROUPS,
  normalizeCropAspectSetting,
  projectedSize,
  refitBoxAroundCenter,
  resolveCropAspect,
  type CropAspectSetting,
  type CropBox,
} from '../../lib/crop';
import styles from './CropPage.module.css';

export function CropPage() {
  const { name = '' } = useParams();
  const navigate = useWorkspaceNavigate();
  const source = useStudioSource();
  const client = useQueryClient();
  const storedCropAspect = useStudioStore((state) => state.cropAspect);
  const cropAspect = normalizeCropAspectSetting(storedCropAspect);
  const setCropAspect = useStudioStore((state) => state.setCropAspect);
  const { pushToast } = useToast();
  const presetsQuery = usePresets();
  const jobsQuery = useJobs();
  const [activeFile, setActiveFile] = useState<string | null>(null);
  const [cropBox, setCropBox] = useState<CropBox>({ x: 0, y: 0, w: 1, h: 1 });
  const [saving, setSaving] = useState(false);
  const [skipping, setSkipping] = useState(false);
  const [finishing, setFinishing] = useState(false);
  const upscaleRunning = Boolean(jobsQuery.data?.some((job) => job.name === name
    && job.kind === 'upscale' && ['queued', 'running'].includes(job.status)));
  const cropJob = jobsQuery.data?.find((job) => job.name === name
    && job.status === 'review' && job.stage === 'crop');
  const statusQuery = useQuery({
    queryKey: queryKeys.crop(name),
    queryFn: () => source.getCropStatus(name),
    enabled: Boolean(name),
    retry: 0,
    refetchInterval: upscaleRunning ? 1_500 : false,
  });
  const status = statusQuery.data;
  const items = status?.items ?? [];
  const readyItems = items.filter((item) => !item.upscale_pending);
  const activeItem = items.find((item) => item.file === activeFile)
    ?? readyItems[0] ?? items[0] ?? null;
  const activeIndex = activeItem ? items.findIndex((item) => item.file === activeItem.file) : -1;
  const cropResolution = resolveCropAspect(
    cropAspect,
    activeItem?.source_size[0] ?? 0,
    activeItem?.source_size[1] ?? 0,
  );
  const effectiveAspect = cropResolution.aspect;

  useEffect(() => {
    if (items.length && !items.some((item) => item.file === activeFile)) {
      setActiveFile((readyItems[0] ?? items[0]).file);
    }
  }, [activeFile, items, readyItems]);

  useEffect(() => {
    if (!activeItem) return;
    setCropBox(resolveCropAspect(cropAspect, activeItem.source_size[0], activeItem.source_size[1]).box);
  }, [activeItem?.file, activeItem?.source_size[0], activeItem?.source_size[1], cropAspect]);

  const changeCropAspect = (value: CropAspectSetting) => {
    setCropAspect(value);
    if (activeItem) {
      setCropBox(resolveCropAspect(value, activeItem.source_size[0], activeItem.source_size[1]).box);
    }
  };

  const nextItem = () => {
    const current = readyItems.findIndex((item) => item.file === activeItem?.file);
    const next = readyItems[Math.min(readyItems.length - 1, current + 1)];
    if (next) setActiveFile(next.file);
  };

  const saveCrop = async (advance: boolean) => {
    if (!activeItem || activeItem.upscale_pending || saving) return;
    setSaving(true);
    try {
      await source.cropUpscaledItem(name, activeItem.file, cropBox);
      await client.invalidateQueries({ queryKey: queryKeys.crop(name) });
      pushToast({ message: `已裁剪 ${activeItem.file}`, tone: 'success' });
      if (advance) nextItem();
    } catch (error) {
      pushToast({ message: error instanceof Error ? error.message : '裁剪保存失败', tone: 'danger' });
    } finally {
      setSaving(false);
    }
  };

  const restore = async () => {
    if (!activeItem) return;
    try {
      await source.restoreUpscaledCrop(name, activeItem.file);
      await client.invalidateQueries({ queryKey: queryKeys.crop(name) });
      pushToast({ message: '已恢复放大图原状', tone: 'success' });
    } catch (error) {
      pushToast({ message: error instanceof Error ? error.message : '恢复失败', tone: 'danger' });
    }
  };

  const skip = async () => {
    if (!activeItem || activeItem.upscale_pending || skipping) return;
    setSkipping(true);
    try {
      await source.skipUpscaledCrop(name, activeItem.file);
      await client.invalidateQueries({ queryKey: queryKeys.crop(name) });
      pushToast({ message: `已跳过 ${activeItem.file} 的裁剪`, tone: 'success' });
      nextItem();
    } catch (error) {
      pushToast({ message: error instanceof Error ? error.message : '无法跳过裁剪', tone: 'danger' });
    } finally {
      setSkipping(false);
    }
  };

  const finish = async () => {
    setFinishing(true);
    try {
      // The job endpoint owns this pipeline's crop gate. Use it when the
      // review job exists so the stage resumes with the same job/config; the
      // dataset endpoint remains for standalone/legacy raw collections.
      if (cropJob) await source.markCropDone(cropJob.id);
      else await source.finishCrop(name);
      await Promise.all([
        client.invalidateQueries({ queryKey: queryKeys.crop(name) }),
        client.invalidateQueries({ queryKey: queryKeys.datasets }),
        client.invalidateQueries({ queryKey: queryKeys.jobs }),
      ]);
      pushToast({ message: '裁剪遍已完成', tone: 'success' });
      navigate(`/project/${encodeURIComponent(name)}/caption`);
    } catch (error) {
      pushToast({ message: error instanceof Error ? error.message : '无法完成裁剪', tone: 'danger' });
    } finally {
      setFinishing(false);
    }
  };

  useEffect(() => {
    const keydown = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null;
      if (target?.matches('input, textarea, select, [contenteditable="true"]')) return;
      if (event.key.toLowerCase() === 'j') {
        event.preventDefault();
        const current = readyItems.findIndex((item) => item.file === activeItem?.file);
        const next = readyItems[Math.min(readyItems.length - 1, current + 1)];
        if (next) setActiveFile(next.file);
      } else if (event.key.toLowerCase() === 'k') {
        event.preventDefault();
        const current = readyItems.findIndex((item) => item.file === activeItem?.file);
        const previous = readyItems[Math.max(0, current - 1)];
        if (previous) setActiveFile(previous.file);
      }
    };
    window.addEventListener('keydown', keydown);
    return () => window.removeEventListener('keydown', keydown);
  }, [activeItem?.file, readyItems]);

  const projected = activeItem ? projectedSize(cropBox, activeItem.source_size[0], activeItem.source_size[1]) : [0, 0];
  const preset = presetsQuery.data?.presets.find((entry) => entry.id === status?.preset);
  const bucket = activeItem && preset ? bucketFit(projected[0], projected[1], preset) : null;
  const ratio = activeItem ? aspectOfBox(cropBox, activeItem.source_size[0], activeItem.source_size[1]) : 0;

  const inspector = (
    <div className={styles.inspector}>
      <section className={styles.section}>
        <span className={styles.label}>裁剪比例</span>
        <Select aria-label="裁剪比例" value={cropAspect} onChange={(event) => changeCropAspect(event.target.value as CropAspectSetting)}>
          <option value="auto">自动（最接近比例）</option>
          <option value="free">自由裁剪</option>
          {CROP_ASPECT_GROUPS.map((group) => (
            <optgroup key={group.label} label={group.label}>
              {group.entries.map((entry) => <option key={entry.id} value={entry.id}>{entry.label}</option>)}
            </optgroup>
          ))}
        </Select>
        {cropResolution.mode === 'auto' && cropResolution.entry && (
          <p className={styles.matchHint}>最接近：{cropResolution.entry.id} · {cropResolution.entry.name}</p>
        )}
        <Button
          size="sm"
          icon="refresh"
          onClick={() => activeItem && effectiveAspect
            && setCropBox(refitBoxAroundCenter(cropBox, activeItem.source_size[0], activeItem.source_size[1], effectiveAspect))}
          disabled={!activeItem || !effectiveAspect}
        >重新适配</Button>
      </section>
      <section className={styles.section}>
        <span className={styles.label}>投影</span>
        <div className={styles.readout}>
          <div><span>输出</span><strong>{projected[0]} × {projected[1]}</strong></div>
          <div><span>比例</span><strong>{cropResolution.mode === 'auto' && cropResolution.entry ? `自动 · ${cropResolution.entry.id}` : ratio.toFixed(3)}</strong></div>
          {bucket && <div><span>桶位</span><strong>{bucket.width} × {bucket.height}</strong></div>}
        </div>
      </section>
      <section className={styles.section}>
        <span className={styles.label}>源图</span>
        <p>{activeItem
          ? activeItem.upscale_pending
            ? '等待 SeedVR2 放大完成'
            : `${activeItem.source_size[0]} × ${activeItem.source_size[1]} · ${activeItem.source_variant === 'hr_src' ? 'SeedVR2 放大图' : activeItem.source_variant === 'norm' ? '几何整理图' : '原图'}`
          : '等待图片'}</p>
        <Button size="sm" icon="restore" onClick={restore} disabled={!activeItem || !activeItem.cropped || activeItem.upscale_pending}>恢复放大图</Button>
      </section>
      <section className={styles.section}>
        <span className={styles.label}>说明</span>
        <p>裁剪写入 _hr/，raw 原图保持不变。未裁的图片会原样复制到 _hr/。</p>
      </section>
    </div>
  );

  return (
    <ProjectWorkspace
      name={name}
      stage="crop"
      inspectorTitle="裁剪设置"
      inspectorEyebrow="CROP"
      inspector={inspector}
      commandBar={
        <CommandBar
          left={<span>{activeItem ? `${activeIndex + 1} / ${items.length}` : '等待素材'}</span>}
          center={status ? `${status.cropped} 已裁 · ${status.skipped} 跳过 · ${status.done ? '已完成' : '待完成'}` : '读取裁剪状态…'}
          progress={status?.total ? (status.cropped + status.skipped) / status.total : 0}
          actions={
            <>
              <Button size="sm" icon="chevron-left" onClick={() => { const previous = readyItems[Math.max(0, readyItems.findIndex((item) => item.file === activeItem?.file) - 1)]; if (previous) setActiveFile(previous.file); }} disabled={!readyItems.length}>上一张</Button>
              <Button size="sm" onClick={nextItem} disabled={!readyItems.length}>下一张</Button>
              <Button size="sm" onClick={() => void skip()} disabled={!activeItem || activeItem.upscale_pending || skipping}>跳过裁剪</Button>
              <Button size="sm" variant="primary" onClick={() => void saveCrop(false)} disabled={!activeItem || activeItem.upscale_pending || saving}>保存裁剪</Button>
              <Button size="sm" variant="accent" onClick={() => void saveCrop(true)} disabled={!activeItem || activeItem.upscale_pending || saving}>保存并下一张</Button>
              <Button size="sm" variant="accent" icon="check" onClick={() => void finish()} disabled={finishing || !items.length || Boolean(status?.upscale_needed)}>完成裁剪遍</Button>
            </>
          }
        />
      }
    >
      <Page grid={false}>
        <PageHeader
          kicker="CROP / SEEDVR2"
          title="裁剪放大图"
          description="裁剪写入 _hr/，训练和打标使用这份最终像素；raw 原图永远保留。"
          actions={<Badge tone={status?.done ? 'accent' : 'warn'} dot>{status?.done ? '裁剪完成' : '裁剪待完成'}</Badge>}
        />
        {statusQuery.isLoading ? <Loading label="正在读取裁剪队列…" /> : statusQuery.isError ? (
          <EmptyState icon="warning" title="无法读取裁剪状态" action={<Button onClick={() => statusQuery.refetch()}>重试</Button>}>
            {statusQuery.error instanceof Error ? statusQuery.error.message : '服务端没有返回裁剪数据。'}
          </EmptyState>
        ) : !items.length ? (
          <EmptyState icon="crop" title="没有可裁剪的图片">先完成审核和放大。</EmptyState>
        ) : (
          <>
            {Boolean(status?.upscale_needed) && (
              <div className={styles.pendingNotice}>
                <div>
                  <strong>{status?.upscale_needed} 张等待 SeedVR2 放大</strong>
                  <span>已完成的图片已经出现在下面，可以先裁剪；全部放大结束后再点「完成裁剪遍」。</span>
                </div>
                <Button size="sm" variant="accent" icon="upscale" onClick={() => navigate(`/project/${encodeURIComponent(name)}/upscale`)}>查看放大进度</Button>
              </div>
            )}
            <div className={styles.workspace}>
              <div className={styles.canvas}>
                {activeItem && !activeItem.upscale_pending ? (
                  <CropCanvas src={activeItem.source_url} width={activeItem.source_size[0]} height={activeItem.source_size[1]} box={cropBox} aspect={effectiveAspect} onChange={setCropBox} alt={activeItem.file} />
                ) : (
                  <div className={styles.waitingCanvas}>
                    <Icon name="upscale" size={22} />
                    <strong>等待 SeedVR2 放大</strong>
                    <span>{activeItem?.file} 完成后会自动出现在裁剪画布。</span>
                  </div>
                )}
              </div>
              <div className={styles.filmstrip}>
                {items.map((item: CropItem) => {
                  const imageUrl = (item.has_final ? item.final_url : item.source_url) + (item.cropV ? `?v=${item.cropV}` : '');
                  return (
                    <button key={item.file} type="button" className={`${styles.film} ${item.file === activeItem?.file ? styles.filmActive : ''} ${item.upscale_pending ? styles.filmPending : ''}`} onClick={() => setActiveFile(item.file)}>
                      <Thumbnail src={imageUrl} copySrc={imageUrl} alt={item.file} fit="cover" />
                      <span>{item.file}</span>
                      {item.upscale_pending ? <small>等待放大</small> : item.cropped ? <small>已裁剪</small> : item.skipped ? <small>已跳过</small> : null}
                    </button>
                  );
                })}
              </div>
            </div>
          </>
        )}
      </Page>
    </ProjectWorkspace>
  );
}
