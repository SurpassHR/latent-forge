import type { CollectionItem } from '../types/flow';

export interface CollectionSourceTag {
  kind: 'merged' | 'paired';
  label: string;
  icon: 'link' | 'compare';
  title: string;
}

export function getCollectionSourceTag(
  col: CollectionItem,
  collections: CollectionItem[]
): CollectionSourceTag | null {
  const ids = col.sourceCollectionIds || [];
  if (ids.length === 0) return null;
  if (col.datasetType === 'i2i') {
    const hasI2iSource = ids.some(
      (id) => collections.find((c) => c.id === id)?.datasetType === 'i2i'
    );
    if (hasI2iSource) {
      return {
        kind: 'merged',
        label: '关联',
        icon: 'link',
        title: `关联 I2I · 关联 ${ids.length} 个普通 I2I 数据集`,
      };
    }
    return {
      kind: 'paired',
      label: '配对',
      icon: 'compare',
      title: `配对 I2I · Start / End 普通数据集（${ids.length} 源）`,
    };
  }
  return {
    kind: 'merged',
    label: '合并',
    icon: 'link',
    title: `动态合并 · 关联 ${ids.length} 个子数据集`,
  };
}
