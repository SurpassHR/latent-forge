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
