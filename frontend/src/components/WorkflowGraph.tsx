import { useMemo } from 'react';
import type { Workflow, WorkflowNode, WorkflowStep, WorkflowStepKey } from '../api/types';
import styles from './WorkflowGraph.module.css';

const SYMBOL: Record<WorkflowStep['status'], string> = {
  pending: '·', running: '↻', waiting: '!', done: '✓', skipped: '–', failed: '×',
};
const SHORT_LABEL: Partial<Record<WorkflowStepKey, string>> = {
  dataset: '数据', modal: 'Modal', test_train: '测试',
  test_approval: '确认', formal_train: '正式', artifacts: '产物', release: '释放',
};

const DAG_STATUS_SYMBOL: Record<string, string> = {
  pending: '·',
  ready: '·',
  running: '↻',
  waiting: '!',
  done: '✓',
  failed: '×',
  canceled: '×',
  skipped: '–',
};

const DAG_NODE_WIDTH = 236;
const DAG_NODE_HEIGHT = 108;
const DAG_X_GAP = 64;
const DAG_Y_GAP = 18;
const DAG_PAD = 20;

export interface WorkflowNodeBox {
  node: WorkflowNode;
  x: number;
  y: number;
  width: number;
  height: number;
}

export interface WorkflowNodeEdge {
  from: WorkflowNodeBox;
  to: WorkflowNodeBox;
}

export interface WorkflowNodeLayout {
  width: number;
  height: number;
  boxes: WorkflowNodeBox[];
  edges: WorkflowNodeEdge[];
}

/** Lay out a node DAG in columns: dependencies always point to the right. */
export function layoutWorkflowNodes(nodes: WorkflowNode[]): WorkflowNodeLayout {
  if (!nodes.length) return { width: 0, height: 0, boxes: [], edges: [] };
  const byKey = new Map(nodes.map((node) => [node.key, node]));
  const levels = new Map<string, number>();
  const visiting = new Set<string>();

  const levelOf = (node: WorkflowNode): number => {
    const cached = levels.get(node.key);
    if (cached !== undefined) return cached;
    if (visiting.has(node.key)) {
      visiting.delete(node.key);
      return 0;
    }
    visiting.add(node.key);
    let level = 0;
    for (const dependency of node.depends_on || []) {
      const parent = byKey.get(dependency);
      if (parent) level = Math.max(level, levelOf(parent) + 1);
    }
    visiting.delete(node.key);
    levels.set(node.key, level);
    return level;
  };

  const groups = new Map<number, WorkflowNode[]>();
  for (const node of nodes) {
    const level = levelOf(node);
    groups.set(level, [...(groups.get(level) || []), node]);
  }
  const maxLevel = Math.max(...groups.keys());
  const maxRows = Math.max(...[...groups.values()].map((group) => group.length));
  const totalHeight = DAG_PAD * 2 + maxRows * DAG_NODE_HEIGHT
    + Math.max(0, maxRows - 1) * DAG_Y_GAP;

  const boxes: WorkflowNodeBox[] = [];
  for (const [level, group] of [...groups.entries()].sort((a, b) => a[0] - b[0])) {
    const startY = DAG_PAD + Math.max(0, maxRows - group.length)
      * (DAG_NODE_HEIGHT + DAG_Y_GAP) / 2;
    group.forEach((node, index) => {
      boxes.push({
        node,
        x: DAG_PAD + level * (DAG_NODE_WIDTH + DAG_X_GAP),
        y: startY + index * (DAG_NODE_HEIGHT + DAG_Y_GAP),
        width: DAG_NODE_WIDTH,
        height: DAG_NODE_HEIGHT,
      });
    });
  }
  const byNode = new Map(boxes.map((box) => [box.node.key, box]));
  const edges: WorkflowNodeEdge[] = [];
  for (const box of boxes) {
    for (const dependency of box.node.depends_on || []) {
      const from = byNode.get(dependency);
      if (from) edges.push({ from, to: box });
    }
  }
  return {
    width: DAG_PAD * 2 + (maxLevel + 1) * DAG_NODE_WIDTH
      + Math.max(0, maxLevel) * DAG_X_GAP,
    height: totalHeight,
    boxes,
    edges,
  };
}

function edgePath(from: WorkflowNodeBox, to: WorkflowNodeBox): string {
  const sx = from.x + from.width;
  const sy = from.y + from.height / 2;
  const tx = to.x;
  const ty = to.y + to.height / 2;
  const mid = (sx + tx) / 2;
  return `M ${sx} ${sy} C ${mid} ${sy}, ${mid} ${ty}, ${tx} ${ty}`;
}

function nodeDuration(node: WorkflowNode): string {
  const started = Number(node.agent?.started || 0);
  const ended = Number(node.agent?.ended || 0);
  if (started && ended) return `${Math.max(1, Math.round(ended - started))}s`;
  if (started && node.status === 'running') return '运行中';
  return '';
}

function nodeDetail(node: WorkflowNode): string {
  if (node.detail) return node.detail;
  const summary = node.result?.summary;
  if (typeof summary === 'string' && summary.trim()) return summary;
  return node.error || '待处理';
}

function nodeLink(node: WorkflowNode): string {
  const url = node.result?.url;
  if (typeof url === 'string' && url.trim()) return url;
  const link = node.result?.link;
  return typeof link === 'string' ? link : '';
}

function stepFromNode(workflow: Workflow, node: WorkflowNode): WorkflowStep {
  return workflow.steps.find((step) => step.key === node.key) || {
    key: node.key,
    label: node.title,
    status: node.status === 'canceled' ? 'failed' : node.status as WorkflowStep['status'],
    detail: nodeDetail(node),
    action: node.gate || '',
  };
}

export function WorkflowGraph({
  workflow,
  selected,
  onSelect,
}: {
  workflow: Workflow;
  selected?: WorkflowStepKey;
  onSelect: (step: WorkflowStep) => void;
}) {
  const nodes = workflow.nodes || [];
  const layout = useMemo(() => layoutWorkflowNodes(nodes), [nodes]);
  if (nodes.length) {
    return (
      <div className={styles.dagViewport} aria-label="工作流节点图">
        <div className={styles.dagCanvas} style={{ width: layout.width, height: layout.height }}>
          <svg
            className={styles.dagEdges}
            width={layout.width}
            height={layout.height}
            aria-hidden="true"
          >
            {layout.edges.map((edge) => (
              <g key={`${edge.from.node.key}->${edge.to.node.key}`}>
                <path
                  className={`${styles.dagEdge} ${edge.from.node.status === 'done' ? styles.dagEdgeDone : ''}`}
                  d={edgePath(edge.from, edge.to)}
                />
                <circle className={styles.dagDot} cx={edge.from.x + edge.from.width} cy={edge.from.y + edge.from.height / 2} r="3.5" />
                <circle className={styles.dagDot} cx={edge.to.x} cy={edge.to.y + edge.to.height / 2} r="3.5" />
              </g>
            ))}
          </svg>
          {layout.boxes.map(({ node, x, y, width, height }) => {
            const status = node.status === 'canceled' ? 'failed' : node.status;
            const duration = nodeDuration(node);
            const detail = nodeDetail(node);
            const link = nodeLink(node);
            return (
              <button
                type="button"
                key={node.key}
                className={`${styles.dagNode} ${styles[`dag${status[0].toUpperCase()}${status.slice(1)}`] || ''} ${selected === node.key ? styles.selected : ''}`}
                style={{ left: x, top: y, width, height }}
                data-status={node.status}
                aria-label={`${node.title} · ${node.status}`}
                onClick={() => onSelect(stepFromNode(workflow, node))}
              >
                <span className={styles.dagNodeHead}>
                  <span className={styles.dagStatusIcon}>{DAG_STATUS_SYMBOL[node.status] || '·'}</span>
                  <strong className={styles.dagNodeTitle}>{node.title}</strong>
                  {duration && <span className={styles.dagDuration}>{duration}</span>}
                </span>
                <span className={styles.dagNodeMeta}>{node.role} · {node.key}</span>
                <span className={styles.dagNodeDetail}>{detail}</span>
                {link && <span className={styles.dagLink}>{link}</span>}
              </button>
            );
          })}
        </div>
      </div>
    );
  }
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
