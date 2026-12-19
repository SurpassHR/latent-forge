import type { CaptionMode, CropBox, MediaAsset } from '../types/flow';

export interface McpToolDef {
  name: string;
  description: string;
  examplePrompt: string;
}

export const MCP_TOOLS_CATALOG: McpToolDef[] = [
  {
    name: 'ldp_dataset_status',
    description: '读取当前项目/数据集的图片数、放大与打标覆盖率',
    examplePrompt: '检查当前数据集与服务器状态',
  },
  {
    name: 'ldp_upscale_batch',
    description: '调用 SeedVR2 对当前选中或未放大的图片进行高清放大',
    examplePrompt: '使用 SeedVR2 放大当前选中的图片',
  },
  {
    name: 'ldp_caption_batch',
    description: '调用 JoyCaption Metal / 辅助模型批量生成或重打标',
    examplePrompt: '为当前所有未打标图片执行 AI 批量打标',
  },
  {
    name: 'ldp_crop_inspect',
    description: '检查图像裁切状态与长宽比分布，提示待裁切项',
    examplePrompt: '检查哪些图片还未完成裁切或放大',
  },
  {
    name: 'studio_fizgig_status',
    description: '查看 Fizgig / ComfyUI / JoyCaption 训练与推理节点在线状态',
    examplePrompt: '检测训练和推理服务器在线状态',
  },
  {
    name: 'studio_modal_control',
    description: '启动或停止 Modal GPU 容器，查看自动释放策略',
    examplePrompt: '唤醒 Modal GPU 节点准备训练',
  },
  {
    name: 'studio_train_enqueue',
    description: '将数据集配置并推送至全局训练队列（支持 0.25 MP 先行测试）',
    examplePrompt: '把 test 数据集推送到训练队列',
  },
  {
    name: 'studio_train_continue',
    description: '从最新 checkpoint 为已完成的 LoRA 任务追加训练轮次',
    examplePrompt: '查看当前训练队列与模型产出情况',
  },
];

function loadImageElement(src: string): Promise<HTMLImageElement> {
  return new Promise((resolve, reject) => {
    const img = new Image();
    img.crossOrigin = 'anonymous';
    img.onload = () => resolve(img);
    img.onerror = (err) => reject(err);
    img.src = src;
  });
}

function buildSvgCroppedFallback(srcUrl: string, box: CropBox): string | null {
  if (!srcUrl.startsWith('data:image/svg+xml')) return null;
  try {
    const commaIdx = srcUrl.indexOf(',');
    if (commaIdx === -1) return null;
    const rawSvg = decodeURIComponent(srcUrl.slice(commaIdx + 1));
    const viewBoxMatch = rawSvg.match(/viewBox="([\d.\s-]+)"/);
    if (!viewBoxMatch) return null;
    const [vx, vy, vw, vh] = viewBoxMatch[1].trim().split(/\s+/).map(Number);
    if (!vw || !vh) return null;

    const nx = vx + (box.x / 100) * vw;
    const ny = vy + (box.y / 100) * vh;
    const nw = Math.max(10, (box.w / 100) * vw);
    const nh = Math.max(10, (box.h / 100) * vh);

    const updated = rawSvg
      .replace(/viewBox="[^"]+"/, `viewBox="${nx.toFixed(1)} ${ny.toFixed(1)} ${nw.toFixed(1)} ${nh.toFixed(1)}"`)
      .replace(/width="[^"]+"/, `width="${Math.round(nw)}"`)
      .replace(/height="[^"]+"/, `height="${Math.round(nh)}"`);
    return `data:image/svg+xml;utf8,${encodeURIComponent(updated)}`;
  } catch {
    return null;
  }
}

/**
 * Render a genuine cropped PNG data URL using an offscreen <canvas>.
 * Falls back cleanly to a viewBox-cropped SVG if canvas rendering fails.
 */
export async function cropImageDataUrl(
  srcUrl: string,
  box: CropBox
): Promise<{ url: string; width: number; height: number; numericRatio: number }> {
  try {
    const img = await loadImageElement(srcUrl);
    const naturalW = img.naturalWidth || img.width || 800;
    const naturalH = img.naturalHeight || img.height || 800;
    const sx = Math.max(0, Math.round((box.x / 100) * naturalW));
    const sy = Math.max(0, Math.round((box.y / 100) * naturalH));
    const sw = Math.max(16, Math.min(naturalW - sx, Math.round((box.w / 100) * naturalW)));
    const sh = Math.max(16, Math.min(naturalH - sy, Math.round((box.h / 100) * naturalH)));

    const canvas = document.createElement('canvas');
    canvas.width = sw;
    canvas.height = sh;
    const ctx = canvas.getContext('2d');
    if (ctx) {
      ctx.drawImage(img, sx, sy, sw, sh, 0, 0, sw, sh);
      const dataUrl = canvas.toDataURL('image/png');
      return {
        url: dataUrl,
        width: sw,
        height: sh,
        numericRatio: Number((sw / sh).toFixed(3)),
      };
    }
  } catch {
    // Fallback below
  }

  const svgFallback = buildSvgCroppedFallback(srcUrl, box);
  const w = Math.max(120, Math.round(box.w * 8));
  const h = Math.max(120, Math.round(box.h * 8));
  return {
    url: svgFallback || srcUrl,
    width: w,
    height: h,
    numericRatio: Number((w / h).toFixed(3)),
  };
}

export function generateMockCaption(
  asset: MediaAsset,
  triggerWord = '',
  mode: CaptionMode = 'long'
): string {
  const triggerPrefix = triggerWord.trim() ? `${triggerWord.trim()}, ` : '';
  const lower = `${asset.title} ${asset.prompt || ''}`.toLowerCase();

  let subject = 'a stylized digital subject framed in clean studio lighting';
  let tags = 'clean linework, high contrast, studio framing, detailed shading';

  if (lower.includes('cartoon') || lower.includes('beanie') || lower.includes('rick')) {
    subject =
      'a side-profile 2D cartoon portrait of a bearded person wearing thick-rimmed glasses and a dark knit beanie against a pure obsidian backdrop';
    tags = 'side profile, beanie, glasses, beard, 2d cel shading, solid black background';
  } else if (lower.includes('image.png') || lower.includes('mono')) {
    subject =
      'a dramatic monochrome low-key side-profile photograph with crisp silver rim lighting outlining the brow, glasses, and knit cap';
    tags = 'monochrome, rim light, low-key portrait, silhouette, studio photography';
  } else if (lower.includes('suit') || lower.includes('ivy')) {
    subject =
      'a full-body illustration of a character in a tailored navy blazer, olive necktie, and grey trousers standing before an ivy-covered stone staircase';
    tags = 'navy blazer, olive tie, ivy wall, stone steps, character sheet, crisp outline';
  } else if (lower.includes('plaid')) {
    subject =
      'a front-facing character study wearing a red plaid flannel shirt and dark tapered trousers on a neutral light studio backdrop';
    tags = 'plaid shirt, full body, neutral background, character turnaround';
  } else if (lower.includes('avatar') || lower.includes('peach')) {
    subject =
      'a warm flat-shaded bust portrait with a friendly expression against a soft peach pastel backdrop';
    tags = 'warm palette, portrait, flat shading, peach backdrop, smiling';
  } else if (lower.includes('horizon') || lower.includes('scene') || lower.includes('evening')) {
    subject =
      'a wide cinematic twilight landscape featuring layered dark mountain ridges beneath a glowing amber-indigo sky';
    tags = 'cinematic wide shot, twilight, layered mountains, atmospheric glow';
  }

  if (mode === 'tags') {
    return `${triggerPrefix}${tags}`;
  }
  if (mode === 'short') {
    return `${triggerPrefix}${subject}.`;
  }
  return `${triggerPrefix}${subject}, rendered with crisp edges, balanced tonal contrast, and consistent composition suitable for LoRA dataset training.`;
}

export function generateMockSamplePrompts(
  datasetName: string,
  triggerWord: string,
  captions: string[]
): string[] {
  const tw = triggerWord.trim() || datasetName;
  const firstHint = captions[0]?.slice(0, 60) || 'studio portrait with dramatic rim lighting';
  return [
    `${tw}, close-up side profile portrait under crisp studio rim lighting, clean dark backdrop`,
    `${tw}, three-quarter view standing beside an ivy-covered stone wall, natural afternoon light`,
    `${tw}, expressive dynamic pose inspired by ${firstHint}`,
    `${tw}, wide atmospheric establishing shot with consistent cel-shaded linework`,
  ];
}
