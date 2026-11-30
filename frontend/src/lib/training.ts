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

/**
 * Fizgig's Target Megapixels choices (families/launch.py dataset_toml).
 * The trainer takes a square of this area on the 16-pixel grid, so the
 * resolution is never typed in pixels: 2.4 MP is 1536x1536, 1.0 MP is 992.
 */
export const TRAIN_MEGAPIXELS = [
  '0.25', '0.37', '0.5', '0.75', '1.0', '1.05', '1.5', '2.0', '2.4', '3.0', '4.2',
] as const;

/** The square side a Target Megapixels value trains at (launch.py train_side). */
export function trainSide(megapixels: string | number): number {
  const area = Number(megapixels) * 1_000_000;
  if (!Number.isFinite(area) || area <= 0) return 0;
  return Math.floor(Math.floor(Math.sqrt(area)) / 16) * 16;
}

/** "2.4" -> "2.4 MP · 1536×1536" so the pixel size is visible in the picker. */
export function megapixelLabel(megapixels: string): string {
  const side = trainSide(megapixels);
  return side ? `${megapixels} MP · ${side}×${side}` : `${megapixels} MP`;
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
