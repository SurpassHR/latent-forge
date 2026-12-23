import React from 'react';
import { createPortal } from 'react-dom';
import { PairCompareModal } from '../PairCompareModal';
import {
  toFullRefMediaUrl,
  toVirtualMediaAsset,
  type SampleCompareContext,
} from './trainingFormatters';

interface TrainingSampleCompareModalProps {
  sampleCompare: SampleCompareContext | null;
  setSampleCompare: React.Dispatch<React.SetStateAction<SampleCompareContext | null>>;
  onToast: (msg: string) => void;
}

export const TrainingSampleCompareModal: React.FC<TrainingSampleCompareModalProps> = ({
  sampleCompare,
  setSampleCompare,
  onToast,
}) => {
  if (!sampleCompare) return null;

  const activeSample = sampleCompare.samples[sampleCompare.index];
  if (!activeSample) return null;

  let refUrl = activeSample.refUrl || '';
  let refTitle = activeSample.refTitle || '参考原图';
  if (!refUrl && sampleCompare.refs && sampleCompare.refs.length > 0) {
    const refIdx =
      typeof activeSample.idx === 'number'
        ? activeSample.idx
        : sampleCompare.index % sampleCompare.refs.length;
    const fallbackRef = sampleCompare.refs[refIdx];
    if (fallbackRef) {
      refUrl = toFullRefMediaUrl(fallbackRef.thumbnailUrl);
      refTitle = fallbackRef.title || refTitle;
    }
  }

  const epoch0Sample =
    activeSample.epoch > 0
      ? sampleCompare.samples.find(
          (s) =>
            s.epoch === 0 &&
            (typeof activeSample.idx === 'number' && typeof s.idx === 'number'
              ? s.idx === activeSample.idx
              : s.prompt === activeSample.prompt)
        )
      : undefined;

  const hasBothModes = Boolean(refUrl && epoch0Sample);
  const useEpoch0 =
    Boolean(epoch0Sample) && (sampleCompare.compareBase === 'epoch0' || !refUrl);
  const singleImageOnly = !refUrl && !epoch0Sample;
  const leftUrl = useEpoch0 ? epoch0Sample!.thumbnailUrl : refUrl || activeSample.thumbnailUrl;
  const leftTitle = useEpoch0 ? `Epoch 0 基线` : refTitle;
  const leftLabel = useEpoch0 ? 'Epoch 0 基线' : '参考原图';
  const rightLabel = `Epoch ${activeSample.epoch} 输出`;

  const startAsset = toVirtualMediaAsset(
    `cmp-start-${activeSample.id}`,
    leftTitle,
    leftUrl
  );
  const endAsset = toVirtualMediaAsset(
    `cmp-end-${activeSample.id}`,
    `Epoch ${activeSample.epoch} · ${activeSample.id}`,
    activeSample.thumbnailUrl
  );
  const totalSamples = sampleCompare.samples.length;

  return createPortal(
    <PairCompareModal
      backdropClassName="flow-modal-backdrop--stacked"
      title={`采样对比与指令 · ${sampleCompare.title} · Epoch ${activeSample.epoch}`}
      subtitle={
        singleImageOnly
          ? `${activeSample.id}`
          : `${leftTitle} → Epoch ${activeSample.epoch} 输出`
      }
      leftLabel={leftLabel}
      rightLabel={rightLabel}
      hideRatioMeta
      singleImageOnly={singleImageOnly}
      defaultCompareLayout="side-by-side"
      readOnlyInstruction
      primaryActionLabel="复制指令"
      compareModeLabel={
        hasBothModes
          ? sampleCompare.compareBase === 'ref'
            ? '切换对比：Epoch 0'
            : '切换对比：参考原图'
          : undefined
      }
      onToggleCompareMode={
        hasBothModes
          ? () =>
              setSampleCompare((prev) =>
                prev
                  ? { ...prev, compareBase: prev.compareBase === 'ref' ? 'epoch0' : 'ref' }
                  : null
              )
          : undefined
      }
      counterLabel={totalSamples > 1 ? `${sampleCompare.index + 1} / ${totalSamples}` : undefined}
      onPrev={
        totalSamples > 1
          ? () =>
              setSampleCompare((prev) =>
                prev
                  ? {
                      ...prev,
                      index: (prev.index - 1 + prev.samples.length) % prev.samples.length,
                    }
                  : null
              )
          : undefined
      }
      onNext={
        totalSamples > 1
          ? () =>
              setSampleCompare((prev) =>
                prev ? { ...prev, index: (prev.index + 1) % prev.samples.length } : null
              )
          : undefined
      }
      startAsset={startAsset}
      endAsset={endAsset}
      instruction={activeSample.prompt || ''}
      onClose={() => setSampleCompare(null)}
      onSave={(inst) => {
        if (inst && navigator.clipboard?.writeText) {
          void navigator.clipboard.writeText(inst).then(
            () => onToast('已复制采样指令'),
            () => onToast('复制指令失败')
          );
        } else if (inst) {
          onToast('当前环境不支持剪贴板写入');
        }
      }}
    />,
    document.body
  );
};
