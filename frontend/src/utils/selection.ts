export interface SelectionCandidate {
  id: string;
  trashed?: boolean;
}

export interface SelectionPartition {
  assetIds: string[];
  collectionIds: string[];
}

export function partitionSelection(
  selectedIds: readonly string[],
  assets: readonly SelectionCandidate[],
  collections: readonly SelectionCandidate[]
): SelectionPartition {
  const activeAssetIds = new Set(assets.filter((asset) => !asset.trashed).map((asset) => asset.id));
  const activeCollectionIds = new Set(
    collections.filter((collection) => !collection.trashed).map((collection) => collection.id)
  );
  const seen = new Set<string>();
  const assetIds: string[] = [];
  const collectionIds: string[] = [];

  for (const id of selectedIds) {
    if (seen.has(id)) continue;
    seen.add(id);
    if (activeAssetIds.has(id)) {
      assetIds.push(id);
    } else if (activeCollectionIds.has(id)) {
      collectionIds.push(id);
    }
  }

  return { assetIds, collectionIds };
}
