import { Button, Modal } from '@xmsthc/studio-ui';
import type { TrainingQueueJob, TrainingSample } from '../../api/types';
import { formatResolution, useImageSize } from '../../lib/image';
import { promptForSample } from './samplePrompt';
import styles from './SampleImageModal.module.css';

export function SampleImageModal({
  sample,
  job,
  url,
  onClose,
}: {
  sample: TrainingSample | null;
  job: TrainingQueueJob | null;
  url: string;
  onClose: () => void;
}) {
  const imageSize = useImageSize(url);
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
        <div className={styles.media}>
          <img src={url} alt={sample.name} onLoad={imageSize.onLoad} />
          <span className={styles.resolution}>{formatResolution(imageSize.size)}</span>
        </div>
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
