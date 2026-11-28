/** Keep the prompt editor's text and the list sent to the API in sync. */

export function parsePrompts(value: string): string[] {
  const prompts: string[] = [];
  const seen = new Set<string>();
  for (const row of value.split('\n')) {
    const line = row.trim().replace(/^(?:[-*•]\s+|\d+[.)、]\s*)/, '').trim();
    if (!line) continue;
    const key = line.toLocaleLowerCase();
    if (seen.has(key)) continue;
    seen.add(key);
    prompts.push(line);
  }
  return prompts;
}

export function appendPrompts(current: string, generated: string[]): string {
  const merged = [...parsePrompts(current)];
  const seen = new Set(merged.map((line) => line.toLocaleLowerCase()));
  for (const raw of generated) {
    for (const line of parsePrompts(raw)) {
      const key = line.toLocaleLowerCase();
      if (seen.has(key)) continue;
      seen.add(key);
      merged.push(line);
    }
  }
  return merged.join('\n');
}
