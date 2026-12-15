import { useId } from 'react';
import { Field, Input } from '@xmsthc/studio-ui';

export const SERIES_MAX_LENGTH = 64;

export function seriesNameError(value: string): string {
  if (/[\u0000-\u001f\u007f-\u009f\u2028\u2029]/.test(value)) return '系列名称不能包含换行或控制字符';
  const series = value.trim();
  if (!series) return '';
  if (series.length > SERIES_MAX_LENGTH) return `系列名称最多 ${SERIES_MAX_LENGTH} 个字符`;
  if (/[/\\]/.test(series) || series.includes('..')) return '系列名称不能包含 /、\\ 或 ..';
  return '';
}

export function collectSeriesOptions(datasets: Array<{ series?: string }> | undefined): string[] {
  const names = new Set<string>();
  for (const dataset of datasets ?? []) {
    const series = dataset.series?.trim();
    if (series) names.add(series);
  }
  return [...names].sort((a, b) => a.localeCompare(b, 'zh'));
}

export function SeriesField({
  value,
  onChange,
  options,
  hint = '可选；可从已有系列选择或输入新名称，留空表示未分组。仅用于数据集库分组，不会移动目录。',
  placeholder = '例如 miku_series',
  disabled = false,
}: {
  value: string;
  onChange: (value: string) => void;
  options: string[];
  hint?: string;
  placeholder?: string;
  disabled?: boolean;
}) {
  const listId = useId();
  const error = seriesNameError(value);
  return (
    <>
      <Field label="系列" hint={hint} error={error || undefined}>
        <Input
          list={listId}
          value={value}
          onChange={(event) => onChange(event.target.value)}
          placeholder={placeholder}
          disabled={disabled}
          autoComplete="off"
        />
      </Field>
      <datalist id={listId}>
        {options.map((option) => <option key={option} value={option} />)}
      </datalist>
    </>
  );
}
