import { useEffect } from 'react';
import { Button, Icon, Modal } from '@xmsthc/studio-ui';
import type { TrainingQueueJob, TrainingSample } from '../../api/types';
import { formatResolution, useImageSize } from '../../lib/image';
import { MediaViewport } from '../../components/MediaPreview';
import { groupSamplesByPrompt, promptForSample } from './samplePrompt';
import styles from './SampleImageModal.module.css';

export function SampleImageModal({
  sample,
  job,
  url,
  onNavigate,
  onClose,
}: {
  sample: TrainingSample | null;
  job: TrainingQueueJob | null;
  url: string;
  onNavigate: (sample: TrainingSample) => void;
  onClose: () => void;
}) {
  const imageSize = useImageSize(url);
  const groups = groupSamplesByPrompt(job?.samples, job?.sample_prompts);
  const group = sample
    ? groups.find((entry) => entry.samples.some((item) =>
      item.path === sample.path && item.name === sample.name))
    : undefined;
  const samples = group?.samples ?? (sample ? [sample] : []);
  const index = sample ? samples.findIndex((item) => item.path === sample.path) : -1;
  const previous = index > 0 ? samples[index - 1] : null;
  const next = index >= 0 && index < samples.length - 1 ? samples[index + 1] : null;
  const groupNumber = group
    ? (group.index == null ? groups.indexOf(group) + 1 : group.index + 1)
    : null;

  useEffect(() => {
    if (!sample || (!previous && !next)) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.defaultPrevented || event.altKey || event.ctrlKey || event.metaKey) return;
      const target = event.target as HTMLElement | null;
      if (target?.closest('input, textarea, select, [contenteditable="true"]')) return;
      if (event.key === 'ArrowLeft' && previous) {
        event.preventDefault();
        onNavigate(previous);
      } else if (event.key === 'ArrowRight' && next) {
        event.preventDefault();
        onNavigate(next);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [next, onNavigate, previous, sample]);

  if (!sample) return null;

  return (
    <Modal
      open
      wide
      title={`样例图 · epoch ${sample.epoch ?? '—'}`}
      onClose={onClose}
      footer={<Button onClick={onClose}>关闭</Button>}
    >
      <div className={styles.detail}>
        <MediaViewport
          className={styles.media}
          imageClassName={styles.image}
          src={url}
          copySrc={url}
          alt={sample.name}
          fit="contain"
          onLoad={imageSize.onLoad}
        >
          {samples.length > 1 && (
            <>
              <button
                type="button"
                className={`${styles.navButton} ${styles.navPrevious}`}
                aria-label="上一张样例图"
                disabled={!previous}
                onClick={() => previous && onNavigate(previous)}
              >
                <Icon name="chevron-left" size={22} />
              </button>
              <button
                type="button"
                className={`${styles.navButton} ${styles.navNext}`}
                aria-label="下一张样例图"
                disabled={!next}
                onClick={() => next && onNavigate(next)}
              >
                <Icon name="chevron-right" size={22} />
              </button>
            </>
          )}
          <div className={styles.imageMeta}>
            <span className={styles.resolution}>{formatResolution(imageSize.size)}</span>
            {samples.length > 1 && index >= 0 && (
              <span className={styles.navHint}>
                {groupNumber != null ? `P${groupNumber} · ` : ''}
                {index + 1} / {samples.length} · ← → 切换
              </span>
            )}
          </div>
        </MediaViewport>
        <div className={styles.meta}>
          <div><span>分辨率</span><strong>{formatResolution(imageSize.size)}</strong></div>
          <div><span>Epoch</span><strong>{sample.epoch ?? '—'}</strong></div>
          <div className={styles.wide}><span>文件</span><strong>{sample.name}</strong></div>
          <div><span>任务</span><strong>{job?.name || '—'}</strong></div>
          <div><span>LoRA</span><strong>{job?.lora_name || '—'}</strong></div>
          <div className={styles.wide}>
            <span>Prompt</span>
            <pre>{promptForSample(sample.name, job?.sample_prompts, sample.prompt)}</pre>
          </div>
          <div className={styles.wide}>
            <span>缓存</span>
            <strong>{sample.local ? `已缓存：${sample.local}` : sample.path || '远端样例'}</strong>
          </div>
        </div>
        <a className={styles.download} href={url} download={sample.name}>下载这张样例</a>
      </div>
    </Modal>
  );
}
