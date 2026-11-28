import { Button, Textarea } from '@xmsthc/studio-ui';
import { parsePrompts } from './samplePromptText';
import styles from './TrainPage.module.css';

export function SamplePromptEditor({
  value,
  onChange,
  onGenerate,
  generating = false,
  error = '',
  onOpenSettings,
  trigger = '',
}: {
  value: string;
  onChange: (value: string) => void;
  onGenerate: () => Promise<void> | void;
  generating?: boolean;
  error?: string;
  onOpenSettings?: () => void;
  trigger?: string;
}) {
  const count = parsePrompts(value).length;
  return (
    <div className={styles.promptEditor}>
      <div className={styles.promptHead}>
        <span className={styles.label}>采样 prompts</span>
        <span className={styles.promptCount}>{count} 条</span>
      </div>
      <Textarea
        aria-label="采样 prompts"
        rows={6}
        value={value}
        onChange={(event) => onChange(event.target.value)}
        placeholder={'miku_stage, portrait in soft light\nmiku_stage, full body on a rooftop at dusk'}
        spellCheck={false}
      />
      <div className={styles.promptActions}>
        <Button size="sm" icon="sparkles" loading={generating} onClick={() => void onGenerate()}>
          {generating ? '生成中…' : 'AI 生成 4 条'}
        </Button>
        <Button size="sm" variant="quiet" onClick={() => onChange('')} disabled={!value.trim()}>
          清空
        </Button>
      </div>
      <p className={styles.hint}>
        每行一条（最多 12 条）；Fizgig 每个 epoch 会为每条 prompt 生成样例。AI 生成会追加不重复的行。
        {trigger && <> 数据集触发词 <code>{trigger}</code> 会在入队时自动放到每条 prompt 开头。</>}
      </p>
      {error && (
        <div className={styles.promptError} role="alert">
          <span>{error}</span>
          {onOpenSettings && (
            <button type="button" onClick={onOpenSettings}>打开设置</button>
          )}
        </div>
      )}
    </div>
  );
}
