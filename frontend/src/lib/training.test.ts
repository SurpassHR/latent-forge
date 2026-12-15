import { describe, expect, it } from 'vitest';
import type { TrainingJobStrategy, TrainingQueueStatus } from '../api/types';
import { formatDate as formatProjectDate } from './project';
import {
  TRAIN_MEGAPIXELS,
  formatBytes,
  formatTrainingDate,
  megapixelLabel,
  trainSide,
  trainingFamilyOptions,
  trainingStatusLabel,
  trainingStatusTone,
  trainingStrategyLabel,
  type TrainingStatusTone,
} from './training';

describe('trainSide', () => {
  it('matches the trainer square area on the 16-pixel grid', () => {
    expect(trainSide('1.0')).toBe(992);
    expect(trainSide('1.05')).toBe(1024);
    expect(trainSide('2.4')).toBe(1536);
    expect(trainSide('4.2')).toBe(2048);
  });

  it('labels the megapixel choice with its pixel size', () => {
    expect(megapixelLabel('2.4')).toBe('2.4 MP · 1536×1536');
  });

  it('offers every choice the trainer accepts, 1536 included', () => {
    expect(TRAIN_MEGAPIXELS).toContain('2.4');
    expect(TRAIN_MEGAPIXELS.map((mp) => trainSide(mp))).toContain(1536);
  });
});

describe('trainingFamilyOptions', () => {
  it('keeps the dropdown explainable before Fizgig loads its schema', () => {
    expect(trainingFamilyOptions([], 'krea2')).toEqual([{
      value: 'krea2',
      label: 'Krea 2 · 默认（Fizgig 就绪后加载完整列表）',
      pendingSchema: true,
    }]);
  });

  it('uses the live schema once available', () => {
    expect(trainingFamilyOptions([
      { key: 'moss_image', display_name: 'MOSS-Image' },
      { key: 'minimax', gui_label: 'MiniMax H3' },
    ], 'krea2')).toEqual([
      { value: 'moss_image', label: 'MOSS-Image', pendingSchema: false },
      { value: 'minimax', label: 'MiniMax H3', pendingSchema: false },
    ]);
  });
});

describe('training queue presentation', () => {
  const statusLabels: Array<[TrainingQueueStatus, string]> = [
    ['queued', '排队中'],
    ['uploading', '上传中'],
    ['starting', '启动中'],
    ['running', '训练中'],
    ['waiting_approval', '测试完成 · 待确认'],
    ['completed', '已完成'],
    ['approved', '测试已通过'],
    ['failed', '失败'],
    ['blocked', '待处理'],
    ['stopped', '已停止'],
    ['canceled', '已取消'],
    ['paused', '已暂停'],
    ['interrupted', '已中断'],
  ];
  const statusTones: Array<[TrainingQueueStatus, TrainingStatusTone]> = [
    ['queued', 'default'],
    ['uploading', 'accent'],
    ['starting', 'accent'],
    ['running', 'accent'],
    ['waiting_approval', 'warn'],
    ['completed', 'accent'],
    ['approved', 'default'],
    ['failed', 'danger'],
    ['blocked', 'danger'],
    ['stopped', 'default'],
    ['canceled', 'default'],
    ['paused', 'default'],
    ['interrupted', 'danger'],
  ];

  it('maps every queue status to the shared Chinese label', () => {
    for (const [status, label] of statusLabels) {
      expect(trainingStatusLabel(status)).toBe(label);
    }
  });

  it('keeps the existing badge tone grouping for every status', () => {
    for (const [status, tone] of statusTones) {
      expect(trainingStatusTone(status)).toBe(tone);
    }
  });

  it('maps test, continue and formal strategies consistently', () => {
    const strategies: Array<[TrainingJobStrategy, string]> = [
      ['test', '测试训练'],
      ['continue', '续训'],
      ['formal', '正式训练'],
    ];
    for (const [strategy, label] of strategies) {
      expect(trainingStrategyLabel(strategy)).toBe(label);
    }
  });

  it('uses safe fallbacks for unknown or missing status and strategy values', () => {
    expect(trainingStatusLabel('future_status')).toBe('未知状态');
    expect(trainingStatusLabel('')).toBe('未知状态');
    expect(trainingStatusLabel(null)).toBe('未知状态');
    expect(trainingStatusLabel(undefined)).toBe('未知状态');
    expect(trainingStatusTone('future_status')).toBe('default');
    expect(trainingStatusTone(null)).toBe('default');
    expect(trainingStrategyLabel('future_strategy')).toBe('未知策略');
    expect(trainingStrategyLabel('')).toBe('未知策略');
    expect(trainingStrategyLabel(null)).toBe('未知策略');
    expect(trainingStrategyLabel(undefined)).toBe('未知策略');
  });
});

describe('formatBytes', () => {
  it('returns a placeholder for zero, negative and non-finite values', () => {
    expect(formatBytes()).toBe('—');
    expect(formatBytes(null)).toBe('—');
    expect(formatBytes(0)).toBe('—');
    expect(formatBytes(-1)).toBe('—');
    expect(formatBytes(Number.NaN)).toBe('—');
    expect(formatBytes(Number.POSITIVE_INFINITY)).toBe('—');
    expect(formatBytes(Number.NEGATIVE_INFINITY)).toBe('—');
  });

  it('formats bytes below one kilobyte as whole bytes', () => {
    expect(formatBytes(0.4)).toBe('1 B');
    expect(formatBytes(1)).toBe('1 B');
    expect(formatBytes(512)).toBe('512 B');
    expect(formatBytes(1023)).toBe('1023 B');
  });

  it('uses KB, MB and GB at their exact thresholds', () => {
    expect(formatBytes(1 << 10)).toBe('1 KB');
    expect(formatBytes(1536)).toBe('2 KB');
    expect(formatBytes(1 << 20)).toBe('1 MB');
    expect(formatBytes(1.5 * (1 << 20))).toBe('2 MB');
    expect(formatBytes(1 << 30)).toBe('1.0 GB');
    expect(formatBytes(2.5 * (1 << 30))).toBe('2.5 GB');
  });

  it('handles extremely large finite values without producing NaN or Infinity text', () => {
    expect(formatBytes(Number.MAX_SAFE_INTEGER)).toBe('8388608.0 GB');
    const huge = formatBytes(Number.MAX_VALUE);
    expect(huge.endsWith(' GB')).toBe(true);
    expect(huge).not.toMatch(/NaN|Infinity/);
  });
});

describe('formatTrainingDate', () => {
  const timestamp = Date.UTC(2026, 11, 15, 14, 30, 45) / 1000;

  it('reuses the project date format by default', () => {
    expect(formatTrainingDate(timestamp)).toBe(formatProjectDate(timestamp));
    expect(formatTrainingDate(timestamp)).not.toContain(':45');
  });

  it('includes seconds only when explicitly requested', () => {
    expect(formatTrainingDate(timestamp, { seconds: true })).toBe(`${formatTrainingDate(timestamp)}:45`);
  });

  it('returns a placeholder for missing, negative and non-finite timestamps', () => {
    expect(formatTrainingDate()).toBe('—');
    expect(formatTrainingDate(null)).toBe('—');
    expect(formatTrainingDate(0)).toBe('—');
    expect(formatTrainingDate(-1)).toBe('—');
    expect(formatTrainingDate(Number.NaN)).toBe('—');
    expect(formatTrainingDate(Number.POSITIVE_INFINITY)).toBe('—');
    expect(formatTrainingDate(Number.NEGATIVE_INFINITY)).toBe('—');
  });
});
