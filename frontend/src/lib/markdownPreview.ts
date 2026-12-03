const FENCE = /^\s*(`{3,}|~{3,})/;
const HEADING = /^\s{0,3}#{1,6}\s+(.*?)\s*#*\s*$/;
const LIST_ITEM = /^\s{0,3}(?:[-+*]|\d+[.)])\s+(.*)$/;
const BLOCK_QUOTE = /^\s{0,3}>\s?(.*)$/;
const HORIZONTAL_RULE = /^\s{0,3}(?:(?:\*\s*){3,}|(?:-\s*){3,}|(?:_\s*){3,})$/;
const TABLE_SEPARATOR_CELL = /^:?-+:?$/;

function stripInlineMarkdown(value: string): string {
  return value
    .replace(/!\[([^\]]*)\]\((?:[^()]|\([^)]*\))*\)/g, '$1')
    .replace(/\[([^\]]+)\]\((?:[^()]|\([^)]*\))*\)/g, '$1')
    .replace(/\[([^\]]+)\]\[[^\]]*\]/g, '$1')
    .replace(/!\[([^\]]*)\]\([^)\n]*$/g, '$1')
    .replace(/\[([^\]]+)\]\([^)\n]*$/g, '$1')
    .replace(/\[([^\]]+)\]/g, '$1')
    .replace(/<((?:https?:\/\/|mailto:)[^>\s]+)>/g, '$1')
    .replace(/<!--.*?-->/g, ' ')
    .replace(/<[^>]+>/g, ' ')
    .replace(/<[^>]*$/g, ' ')
    .replace(/(\*\*|__|~~)(?=\S)(.+?)(?<=\S)\1/g, '$2')
    .replace(/(\*|_)(?=\S)(.+?)(?<=\S)\1/g, '$2')
    .replace(/`+([^`\n]*?)`+/g, '$1')
    .replace(/`+/g, '')
    .replace(/\*+/g, '')
    .replace(/_{2,}/g, '')
    .replace(/\\([\\`*{}\[\]()#+\-.!_>])/g, '$1')
    .replace(/\s+/g, ' ')
    .trim();
}

function tableCells(line: string): string[] {
  return line
    .trim()
    .replace(/^\|/, '')
    .replace(/\|$/, '')
    .split('|')
    .map(stripInlineMarkdown)
    .filter(Boolean);
}

function isTableRow(line: string): boolean {
  const trimmed = line.trim();
  return trimmed.includes('|')
    && (trimmed.startsWith('|') || (trimmed.match(/\|/g)?.length ?? 0) >= 2);
}

function isTableSeparator(line: string): boolean {
  const cells = tableCells(line);
  return cells.length > 0
    && cells.every((cell) => TABLE_SEPARATOR_CELL.test(cell.replace(/\s/g, '')));
}

/**
 * Convert assistant Markdown into inert, single-line preview text.
 * This intentionally does not render HTML or images: the session rail only
 * needs a compact readable summary, not a second full Markdown document.
 */
export function markdownPreview(markdown: string): string {
  const blocks: string[] = [];
  const fenceLines: string[] = [];
  let inFence = false;

  const pushBlock = (block: string) => {
    const clean = stripInlineMarkdown(block);
    if (clean) blocks.push(clean);
  };
  const flushFence = () => {
    pushBlock(fenceLines.join(' '));
    fenceLines.length = 0;
  };

  for (const line of markdown.replace(/\r\n?/g, '\n').split('\n')) {
    if (FENCE.test(line)) {
      if (inFence) flushFence();
      inFence = !inFence;
      continue;
    }
    if (inFence) {
      fenceLines.push(line);
      continue;
    }
    if (!line.trim()) continue;
    if (HORIZONTAL_RULE.test(line)) continue;

    const heading = line.match(HEADING);
    if (heading) {
      pushBlock(heading[1].replace(/\s*\|\s*/g, ' · '));
      continue;
    }

    const listItem = line.match(LIST_ITEM);
    if (listItem) {
      pushBlock(listItem[1].replace(/^\[[ xX]\]\s*/, ''));
      continue;
    }

    const quote = line.match(BLOCK_QUOTE);
    if (quote) {
      pushBlock(quote[1]);
      continue;
    }

    if (isTableRow(line)) {
      if (!isTableSeparator(line)) pushBlock(tableCells(line).join(' · '));
      continue;
    }

    pushBlock(line);
  }

  if (inFence) flushFence();
  return blocks.join(' · ');
}
