import React from 'react';
import { MaterialIcon } from '../MaterialIcon';

interface PrivacyHeroProps {
  dragActive: boolean;
  setDragActive: (active: boolean) => void;
  localFileInputRef: React.RefObject<HTMLInputElement | null>;
  addLocalFiles: (files: FileList | File[]) => void;
  children: React.ReactNode;
  modal?: React.ReactNode;
}

export const PrivacyHero: React.FC<PrivacyHeroProps> = ({
  dragActive,
  setDragActive,
  localFileInputRef,
  addLocalFiles,
  children,
  modal,
}) => {
  return (
    <div
      className={`privacy-page ${dragActive ? 'drag-over' : ''}`}
      onDragOver={(event) => {
        if (!event.dataTransfer.types.includes('Files')) return;
        event.preventDefault();
        event.stopPropagation();
        setDragActive(true);
      }}
      onDragLeave={(event) => {
        if (
          event.relatedTarget &&
          event.currentTarget.contains(event.relatedTarget as Node)
        ) {
          return;
        }
        setDragActive(false);
      }}
      onDrop={(event) => {
        if (!event.dataTransfer.files || event.dataTransfer.files.length === 0) {
          return;
        }
        event.preventDefault();
        event.stopPropagation();
        setDragActive(false);
        addLocalFiles(event.dataTransfer.files);
      }}
    >
      <input
        ref={localFileInputRef}
        type="file"
        accept="image/*"
        multiple
        hidden
        onChange={(event) => {
          if (event.target.files && event.target.files.length > 0) {
            addLocalFiles(event.target.files);
          }
          event.target.value = '';
        }}
      />

      <div className="privacy-page-inner">
        <div className="privacy-hero">
          <div>
            <span className="privacy-eyebrow">独立隐私工具</span>
            <h2>隐私检测</h2>
            <p>
              从集合或本地图像发起批量检测，按原图坐标查看 seg polygon / bbox
              叠加结果，人工复核后保存为新的或指定的标注数据集。
            </p>
          </div>
          <div className="privacy-hero-badges">
            <span className="privacy-hero-badge">
              <MaterialIcon name="shield" size={15} />
              seg 优先 · bbox 回退
            </span>
            <span className="privacy-hero-badge">
              <MaterialIcon name="lock" size={15} />
              不写入日志/遥测
            </span>
          </div>
        </div>
        <div className="privacy-layout">
          {children}
        </div>
      </div>
      {modal}
    </div>
  );
};
