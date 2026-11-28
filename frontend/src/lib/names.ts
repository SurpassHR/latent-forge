/** Dataset names: the server accepts \w, CJK and hyphens (``_NAME_RE``). */
export const DATASET_NAME_PATTERN = /^[\w\u4e00-\u9fff-]+$/;

/** Inline form error for a dataset name, or null when it is usable. */
export function datasetNameError(
  value: string,
  taken: (name: string) => boolean,
): string | null {
  const name = value.trim();
  if (!name) return null;
  if (!DATASET_NAME_PATTERN.test(name)) {
    return '只能用字母、数字、下划线、连字符与中文';
  }
  if (taken(name)) return `已有同名数据集「${name}」，换一个名字`;
  return null;
}

/** ``base`` unless it is taken, then ``base_2``, ``base_3`` … */
export function uniqueDatasetName(base: string, taken: (name: string) => boolean): string {
  if (!taken(base)) return base;
  let index = 2;
  while (taken(`${base}_${index}`)) index += 1;
  return `${base}_${index}`;
}
