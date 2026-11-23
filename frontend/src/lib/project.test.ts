import { describe, expect, it } from 'vitest';
import { canReopenReview, nextProjectStage, projectProgress, stageLabel } from './project';
import type { DatasetDetail, DatasetSummary, JobSummary } from '../api/types';

function dataset(overrides: Partial<DatasetSummary> = {}): DatasetSummary {
  return {
    name: 'miku',
    images: 20,
    captioned: 20,
    trigger: 'miku',
    cover: '',
    built: true,
    has_raw: true,
    mtime: 0,
    reviewed: true,
    hr_src: 20,
    hr: 20,
    crop_done: true,
    ...overrides,
  };
}

describe('nextProjectStage', () => {
  it('sends a parked or waiting collection back to curation', () => {
    expect(nextProjectStage(dataset({ live: true, stage_status: 'review', built: false }))).toBe('curate');
    expect(nextProjectStage(dataset({ live: true, stage_status: 'review', parked: true, built: false }))).toBe('curate');
  });

  it('sends a partially captioned dataset to captioning', () => {
    expect(nextProjectStage(dataset({ captioned: 12 }))).toBe('caption');
  });

  it('returns to the stage of a running background job', () => {
    expect(nextProjectStage(dataset({ live: true, kind: 'caption', stage: 'caption', built: true }))).toBe('caption');
    expect(nextProjectStage(dataset({ live: true, kind: 'upscale', stage: 'upscale', built: true }))).toBe('upscale');
  });

  it('opens a finished dataset at the package stage', () => {
    expect(nextProjectStage(dataset())).toBe('package');
  });

  it('opens an unassembled raw collection at curation for review', () => {
    expect(nextProjectStage(dataset({ built: false, reviewed: false, hr_src: 0, crop_done: false }))).toBe('curate');
  });
});

describe('canReopenReview', () => {
  const detail = (overrides: Partial<DatasetDetail> = {}): DatasetDetail => ({
    name: 'miku',
    items: [],
    trigger: 'miku',
    built: false,
    has_raw: true,
    recoverable: true,
    ...overrides,
  });
  const job = (status: JobSummary['status']): JobSummary => ({
    id: 'job', name: 'miku', status, stage: 'fetch', progress: 0, kind: 'pipeline',
  });

  it('offers review for an unbuilt raw collection with no live job', () => {
    expect(canReopenReview(detail())).toBe(true);
  });

  it('does not offer review after assembly or while a job is live', () => {
    expect(canReopenReview(detail({ built: true }))).toBe(false);
    expect(canReopenReview(detail(), [job('review')])).toBe(false);
    expect(canReopenReview(detail(), [job('running')])).toBe(false);
  });

  it('respects the server recoverable flag', () => {
    expect(canReopenReview(detail({ recoverable: false }))).toBe(false);
  });
});

describe('projectProgress', () => {
  it('uses live job progress when present', () => {
    expect(projectProgress(dataset({ live: true, progress: 0.42 }))).toBe(0.42);
  });

  it('derives progress from caption coverage after assembly', () => {
    expect(projectProgress(dataset({ captioned: 5, images: 20 }))).toBe(0.25);
  });
});

describe('stageLabel', () => {
  it('uses the product vocabulary rather than backend stage names', () => {
    expect(stageLabel('fetch')).toBe('采集与审核');
    expect(stageLabel('caption')).toBe('打标');
    expect(stageLabel('build')).toBe('组装');
  });
});
