import type { Workflow, WorkflowStep, WorkflowStepKey } from '../api/types';
import styles from './WorkflowGraph.module.css';

const SYMBOL: Record<WorkflowStep['status'], string> = {
  pending: '·', running: '↻', waiting: '!', done: '✓', skipped: '–', failed: '×',
};
const SHORT_LABEL: Partial<Record<WorkflowStepKey, string>> = {
  dataset: '数据', modal: 'Modal', test_train: '测试',
  test_approval: '确认', formal_train: '正式', artifacts: '产物', release: '释放',
};

export function WorkflowGraph({
  workflow,
  selected,
  onSelect,
}: {
  workflow: Workflow;
  selected?: WorkflowStepKey;
  onSelect: (step: WorkflowStep) => void;
}) {
  return (
    <div className={styles.viewport} aria-label="工作流步骤">
      <div className={styles.track}>
        {workflow.steps.map((step, index) => (
          <div className={styles.segment} key={step.key}>
            <button
              type="button"
              className={`${styles.node} ${styles[step.status]} ${selected === step.key ? styles.selected : ''}`}
              data-status={step.status}
              onClick={() => onSelect(step)}
              aria-label={`${step.label} · ${step.status}`}
            >
              <span className={styles.nodeIndex}>{String(index + 1).padStart(2, '0')}</span>
              <span className={styles.nodeLabel}>{SHORT_LABEL[step.key] || step.label}</span>
              <span className={styles.nodeStatus} aria-hidden="true">{SYMBOL[step.status]}</span>
              <span className={styles.nodeDetail}>{step.detail || '待处理'}</span>
            </button>
            {index < workflow.steps.length - 1 && (
              <span
                className={`${styles.connector} ${['done', 'skipped'].includes(step.status) ? styles.connectorDone : ''}`}
                aria-hidden="true"
              />
            )}
          </div>
        ))}
      </div>
    </div>
  );
}
