import React from 'react';
import type { TrainingJob, TrainingSample } from '../../types/flow';

interface TrainingSampleStripProps {
  samples: TrainingSample[];
  onSelectSample: (index: number) => void;
}

export const TrainingSampleStrip: React.FC<TrainingSampleStripProps> = ({
  samples,
  onSelectSample,
}) => (
  <div style={{ display: 'flex', gap: 10, overflowX: 'auto', paddingBottom: 4 }}>
    {samples.map((smp, idx) => (
      <button
        key={smp.id}
        type="button"
        onClick={() => onSelectSample(idx)}
        style={{
          width: 116,
          height: 138,
          borderRadius: 12,
          overflow: 'hidden',
          position: 'relative',
          border: '1px solid rgba(255,255,255,0.14)',
          flexShrink: 0,
        }}
      >
        <img
          src={smp.thumbnailUrl}
          alt={smp.prompt}
          style={{ width: '100%', height: '100%', objectFit: 'cover' }}
        />
        <div
          style={{
            position: 'absolute',
            inset: 'auto 0 0 0',
            padding: '14px 6px 5px',
            background: 'linear-gradient(transparent, rgba(0,0,0,0.82))',
            fontSize: 10.5,
            textAlign: 'left',
          }}
        >
          Epoch {smp.epoch}
        </div>
      </button>
    ))}
  </div>
);

interface TrainingSamplePreviewProps {
  job: TrainingJob;
  onOpenSample: (index: number) => void;
}

export const TrainingSamplePreview: React.FC<TrainingSamplePreviewProps> = ({
  job,
  onOpenSample,
}) => (
  <>
                {/* Sample Test Set Summary */}
                {(job.sampleConfig?.valCollectionName ||
                  (job.sampleConfig?.refs && job.sampleConfig.refs.length > 0)) && (
                  <div className="train-sample-refs-bar">
                    <span style={{ fontSize: 11.5, color: 'rgba(255,255,255,0.65)' }}>
                      {job.sampleConfig.valCollectionName
                        ? `验证集：${job.sampleConfig.valCollectionName}`
                        : '采样测试集'}
                      （{job.sampleConfig.refs?.length
                        ? `${job.sampleConfig.refs.length} 张参考图`
                        : `${job.samplePrompts.length} 条提示词`}
                      {' · '}每 {job.sampleConfig.everyNEpochs || '默认'} epoch · 首轮采样：
                      {(job.sampleAtFirst ?? job.sampleConfig.sampleAtFirst ?? false) ? '开' : '关'}）：
                    </span>
                    {job.sampleConfig.refs && job.sampleConfig.refs.length > 0 && (
                      <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                        {job.sampleConfig.refs.map((ref) => (
                          <img
                            key={ref.id}
                            src={ref.thumbnailUrl}
                            alt={ref.title}
                            title={ref.title}
                            style={{
                              width: 30,
                              height: 30,
                              borderRadius: 6,
                              objectFit: 'cover',
                              border: '1px solid rgba(255,255,255,0.16)',
                            }}
                          />
                        ))}
                      </div>
                    )}
                  </div>
                )}

                {/* Live Epoch Sample Previews */}
                {job.samples.length > 0 && (
                  <div>
                    <div style={{ fontSize: 12, color: 'rgba(255,255,255,0.6)', marginBottom: 8 }}>
                      Epoch 实时采样预览（点击放大对比）
                    </div>
                    <TrainingSampleStrip samples={job.samples} onSelectSample={onOpenSample} />
                  </div>
                )}
  </>
);
