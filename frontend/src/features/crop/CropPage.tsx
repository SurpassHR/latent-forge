import { useEffect, useState } from 'react';
import { useParams } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import type { CropItem } from '../../api/types';
import { usePresets } from '../../api/hooks';
import { useStudioSource } from '../../app/DataSourceContext';
import { useWorkspaceNavigate } from '../../app/useWorkspaceNavigate';
import { queryKeys } from '../../app/query';
import { ProjectWorkspace } from '../../app/ProjectWorkspace';
import { Badge, Button, EmptyState, Loading, Select } from '../../components/ui';
import { CommandBar } from '../../components/CommandBar';
import { CropCanvas } from '../../components/CropCanvas';
import { useStudioStore } from '../../store/studio';
import { aspectOfBox, bucketFit, maxCenteredBox, projectedSize, refitBoxAroundCenter, type CropBox } from '../../lib/crop';
import styles from './CropPage.module.css';

const ASPECTS = [
  { value: 1, label: '1:1 正方形' },
  { value: 0.8, label: '4:5 竖幅' },
  { value: 1.25, label: '5:4 横幅' },
  { value: 0.75, label: '3:4 竖幅' },
  { value: 1.333333, label: '4:3 横幅' },
  { value: 0.666667, label: '2:3 竖幅' },
  { value: 1.5, label: '3:2 横幅' },
  { value: 0.5625, label: '9:16 竖长' },
  { value: 1.777778, label: '16:9 横长' },
];

export function CropPage() {
  const { name = '' } = useParams();
  const navigate = useWorkspaceNavigate();
  const source = useStudioSource();
  const client = useQueryClient();
  const cropAspect = useStudioStore((state) => state.cropAspect);
  const setCropAspect = useStudioStore((state) => state.setCropAspect);
  const pushToast = useStudioStore((state) => state.pushToast);
  const presetsQuery = usePresets();
  const [activeFile, setActiveFile] = useState<string | null>(null);
  const [cropBox, setCropBox] = useState<CropBox>({ x: 0, y: 0, w: 1, h: 1 });
  const [saving, setSaving] = useState(false);
  const [finishing, setFinishing] = useState(false);
  const statusQuery = useQuery({
    queryKey: queryKeys.crop(name),
    queryFn: () => source.getCropStatus(name),
    enabled: Boolean(name),
    retry: 0,
  });
  const status = statusQuery.data;
  const items = status?.items ?? [];
  const activeItem = items.find((item) => item.file === activeFile) ?? items[0] ?? null;
  const activeIndex = activeItem ? items.findIndex((item) => item.file === activeItem.file) : -1;

  useEffect(() => {
    if (items.length && !items.some((item) => item.file === activeFile)) {
      setActiveFile(items[0].file);
    }
  }, [activeFile, items]);

  useEffect(() => {
    if (!activeItem) return;
    setCropBox(cropAspect
      ? maxCenteredBox(activeItem.source_size[0], activeItem.source_size[1], cropAspect)
      : { x: 0, y: 0, w: 1, h: 1 });
  }, [activeItem?.file, activeItem?.source_size, cropAspect]);

  const nextItem = () => {
    const next = items[Math.min(items.length - 1, activeIndex + 1)];
    if (next) setActiveFile(next.file);
  };

  const saveCrop = async (advance: boolean) => {
    if (!activeItem || saving) return;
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

  const finish = async () => {
    setFinishing(true);
    try {
      await source.finishCrop(name);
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
        const next = items[Math.min(items.length - 1, activeIndex + 1)];
        if (next) setActiveFile(next.file);
      } else if (event.key.toLowerCase() === 'k') {
        event.preventDefault();
        const previous = items[Math.max(0, activeIndex - 1)];
        if (previous) setActiveFile(previous.file);
      }
    };
    window.addEventListener('keydown', keydown);
    return () => window.removeEventListener('keydown', keydown);
  }, [activeIndex, items]);

  const projected = activeItem ? projectedSize(cropBox, activeItem.source_size[0], activeItem.source_size[1]) : [0, 0];
  const preset = presetsQuery.data?.presets.find((entry) => entry.id === status?.preset);
  const bucket = activeItem && preset ? bucketFit(projected[0], projected[1], preset) : null;
  const ratio = activeItem ? aspectOfBox(cropBox, activeItem.source_size[0], activeItem.source_size[1]) : 0;

  const inspector = (
    <div className={styles.inspector}>
      <section className={styles.section}>
        <span className={styles.label}>裁剪比例</span>
        <Select value={String(cropAspect || '')} onChange={(event) => {
          const value = Number(event.target.value) || 0;
          setCropAspect(value);
          if (activeItem && value) setCropBox(maxCenteredBox(activeItem.source_size[0], activeItem.source_size[1], value));
        }}>
          <option value="">自由裁剪</option>
          {ASPECTS.map((entry) => <option key={entry.value} value={entry.value}>{entry.label}</option>)}
        </Select>
        <Button size="sm" icon="refresh" onClick={() => activeItem && setCropBox(refitBoxAroundCenter(cropBox, activeItem.source_size[0], activeItem.source_size[1], cropAspect))} disabled={!activeItem || !cropAspect}>重新适配</Button>
      </section>
      <section className={styles.section}>
        <span className={styles.label}>投影</span>
        <div className={styles.readout}>
          <div><span>输出</span><strong>{projected[0]} × {projected[1]}</strong></div>
          <div><span>比例</span><strong>{ratio.toFixed(3)}</strong></div>
          {bucket && <div><span>桶位</span><strong>{bucket.width} × {bucket.height}</strong></div>}
        </div>
      </section>
      <section className={styles.section}>
        <span className={styles.label}>源图</span>
        <p>{activeItem ? `${activeItem.source_size[0]} × ${activeItem.source_size[1]} · ${activeItem.source_variant === 'hr_src' ? 'SeedVR2 放大图' : activeItem.source_variant === 'norm' ? '几何整理图' : '原图'}` : '等待图片'}</p>
        <Button size="sm" icon="restore" onClick={restore} disabled={!activeItem || !activeItem.cropped}>恢复放大图</Button>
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
              <Button size="sm" icon="chevron-left" onClick={() => { const previous = items[Math.max(0, activeIndex - 1)]; if (previous) setActiveFile(previous.file); }} disabled={!activeItem}>上一张</Button>
              <Button size="sm" onClick={nextItem} disabled={!activeItem}>跳过 / 下一张</Button>
              <Button size="sm" variant="primary" onClick={() => void saveCrop(false)} disabled={!activeItem || saving}>保存裁剪</Button>
              <Button size="sm" variant="accent" onClick={() => void saveCrop(true)} disabled={!activeItem || saving}>保存并下一张</Button>
              <Button size="sm" variant="accent" icon="check" onClick={() => void finish()} disabled={finishing || !items.length}>完成裁剪遍</Button>
            </>
          }
        />
      }
    >
      <div className={styles.page}>
        <div className={styles.header}>
          <div>
            <span className={styles.kicker}>CROP / SEEDVR2</span>
            <h1>裁剪放大图</h1>
            <p>裁剪写入 _hr/，训练和打标使用这份最终像素；raw 原图永远保留。</p>
          </div>
          <Badge tone={status?.done ? 'accent' : 'warn'} dot>{status?.done ? '裁剪完成' : '裁剪待完成'}</Badge>
        </div>
        {statusQuery.isLoading ? <Loading label="正在读取裁剪队列…" /> : statusQuery.isError ? (
          <EmptyState icon="warning" title="无法读取裁剪状态" action={<Button onClick={() => statusQuery.refetch()}>重试</Button>}>
            {statusQuery.error instanceof Error ? statusQuery.error.message : '服务端没有返回裁剪数据。'}
          </EmptyState>
        ) : status?.upscale_needed ? (
          <EmptyState icon="upscale" title="先完成 SeedVR2 放大" action={<Button variant="accent" icon="upscale" onClick={() => navigate(`/project/${encodeURIComponent(name)}/upscale`)}>去放大</Button>}>
            还有 {status.upscale_needed} 张图片需要放大；完成后再回来裁剪。
          </EmptyState>
        ) : !items.length ? (
          <EmptyState icon="crop" title="没有可裁剪的图片">先完成审核和放大。</EmptyState>
        ) : (
          <div className={styles.workspace}>
            <div className={styles.canvas}>
              {activeItem && <CropCanvas src={activeItem.source_url} width={activeItem.source_size[0]} height={activeItem.source_size[1]} box={cropBox} aspect={cropAspect || null} onChange={setCropBox} alt={activeItem.file} />}
            </div>
            <div className={styles.filmstrip}>
              {items.map((item: CropItem) => (
                <button key={item.file} type="button" className={`${styles.film} ${item.file === activeItem?.file ? styles.filmActive : ''}`} onClick={() => setActiveFile(item.file)}>
                  <img src={(item.has_final ? item.final_url : item.source_url) + (item.cropV ? `?v=${item.cropV}` : '')} alt={item.file} loading="lazy" />
                  <span>{item.file}</span>
                </button>
              ))}
            </div>
          </div>
        )}
      </div>
    </ProjectWorkspace>
  );
}
