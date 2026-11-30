import type { TrainingSample } from '../../api/types';

/** Pick the one preview prompt that produced a Fizgig sample. */

const PROMPT_INDEX = /_e\d+_(\d+)(?=_|\.|$)/i;

export function promptForSample(
  sampleName: string,
  prompts: string[] | undefined,
  explicit?: string,
): string {
  if (explicit?.trim()) return explicit.trim();
  const match = PROMPT_INDEX.exec(sampleName || '');
  if (!match || !prompts?.length) return '—';
  const index = Number(match[1]);
  return prompts[index]?.trim() || '—';
}

export interface SamplePromptGroup {
  key: string;
  prompt: string;
  /** Position in the job's configured prompt list, or null for a live/unknown override. */
  index: number | null;
  samples: TrainingSample[];
}

function sampleOrder(a: TrainingSample, b: TrainingSample): number {
  const ae = a.epoch == null ? Number.POSITIVE_INFINITY : Number(a.epoch);
  const be = b.epoch == null ? Number.POSITIVE_INFINITY : Number(b.epoch);
  if (ae !== be) return ae - be;
  const at = Number(a.time || 0);
  const bt = Number(b.time || 0);
  if (at !== bt) return at - bt;
  return String(a.name || '').localeCompare(String(b.name || ''));
}

/**
 * Group previews by the prompt that produced them.
 *
 * The comparison view is prompt-first: every group is one prompt across its
 * epochs. Known prompts keep the order of the job's prompt list; live override
 * prompts that are not in that snapshot come after them in first-seen order.
 */
export function groupSamplesByPrompt(
  samples: TrainingSample[] | undefined,
  prompts: string[] | undefined,
): SamplePromptGroup[] {
  const configured = new Map<string, number>();
  (prompts || []).forEach((prompt, index) => {
    const text = String(prompt || '').trim();
    if (text && !configured.has(text)) configured.set(text, index);
  });

  const groups = new Map<string, SamplePromptGroup & { first: number }>();
  (samples || []).forEach((sample, position) => {
    const prompt = promptForSample(sample.name, prompts, sample.prompt);
    const key = prompt || '—';
    let group = groups.get(key);
    if (!group) {
      const index = configured.get(key);
      group = {
        key,
        prompt: key,
        index: index == null ? null : index,
        samples: [],
        first: position,
      };
      groups.set(key, group);
    }
    group.samples.push(sample);
  });

  return Array.from(groups.values())
    .map((group) => ({
      key: group.key,
      prompt: group.prompt,
      index: group.index,
      samples: group.samples.sort(sampleOrder),
    }))
    .sort((a, b) => {
      const ai = a.index == null ? Number.POSITIVE_INFINITY : a.index;
      const bi = b.index == null ? Number.POSITIVE_INFINITY : b.index;
      if (ai !== bi) return ai - bi;
      return a.samples[0]?.time && b.samples[0]?.time
        ? Number(a.samples[0].time) - Number(b.samples[0].time)
        : 0;
    });
}

/** Stable prompt-group order, flattened for the image lightbox's arrow keys. */
export function samplesInPromptOrder(
  samples: TrainingSample[] | undefined,
  prompts: string[] | undefined,
): TrainingSample[] {
  return groupSamplesByPrompt(samples, prompts).flatMap((group) => group.samples);
}
