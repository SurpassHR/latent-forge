import assert from 'node:assert/strict';
import test from 'node:test';
import { partitionSelection } from '../frontend/src/utils/selection.ts';

test('partitions active mixed selections and removes duplicates', () => {
  const result = partitionSelection(
    ['asset-1', 'collection-1', 'asset-1', 'collection-2'],
    [
      { id: 'asset-1' },
      { id: 'asset-2' },
      { id: 'asset-trashed', trashed: true },
    ],
    [
      { id: 'collection-1' },
      { id: 'collection-2' },
      { id: 'collection-trashed', trashed: true },
    ]
  );

  assert.deepEqual(result, {
    assetIds: ['asset-1'],
    collectionIds: ['collection-1', 'collection-2'],
  });
});

test('ignores stale, trashed, and unknown selection ids', () => {
  const result = partitionSelection(
    ['asset-trashed', 'collection-trashed', 'missing'],
    [{ id: 'asset-trashed', trashed: true }],
    [{ id: 'collection-trashed', trashed: true }]
  );

  assert.deepEqual(result, { assetIds: [], collectionIds: [] });
});
