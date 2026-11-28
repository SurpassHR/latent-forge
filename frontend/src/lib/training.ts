import type { FizgigSchemaFamily } from '../api/types';

const FAMILY_LABELS: Record<string, string> = {
  krea2: 'Krea 2',
  moss_image: 'MOSS-Image',
  minimax: 'MiniMax H3',
  minimax_image: 'MiniMax H3 Image',
  klein: 'Klein',
  flux3: 'FLUX.3',
  qwen_image21: 'Qwen Image 2.1',
  sdxl: 'SDXL',
  anima: 'Anima',
  zimage: 'Z-Image',
  zimage_base: 'Z-Image Base',
  acestep15xl: 'ACE-Step 1.5 XL',
  fibo2: 'Fibo 2',
  vimoo: 'Vimoo',
};

export interface TrainingFamilyOption {
  value: string;
  label: string;
  pendingSchema: boolean;
}

/** Keep the series picker explainable while Fizgig is stopped or unreachable. */
export function trainingFamilyOptions(
  families: FizgigSchemaFamily[],
  fallback: string,
): TrainingFamilyOption[] {
  if (families.length) {
    return families.map((family) => ({
      value: family.key,
      label: family.gui_label || family.display_name || family.key,
      pendingSchema: false,
    }));
  }
  const value = fallback || 'krea2';
  return [{
    value,
    label: `${FAMILY_LABELS[value] || value} · 默认（Fizgig 就绪后加载完整列表）`,
    pendingSchema: true,
  }];
}
