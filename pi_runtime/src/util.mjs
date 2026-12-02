export function textFromContent(content) {
  if (typeof content === 'string') return content;
  if (!Array.isArray(content)) return '';
  return content.map((block) => {
    if (!block || typeof block !== 'object') return '';
    if (block.type === 'text') return String(block.text ?? '');
    if (block.type === 'image') return '[image]';
    if (block.type === 'toolCall') return '';
    return '';
  }).filter(Boolean).join('\n');
}

export function thinkingFromContent(content) {
  if (!Array.isArray(content)) return '';
  return content.map((block) => {
    if (!block || typeof block !== 'object') return '';
    if (block.type !== 'thinking' || block.redacted) return '';
    return String(block.thinking ?? block.text ?? '');
  }).filter(Boolean).join('\n\n');
}

export function previewResult(result, limit = 20_000) {
  if (!result) return '';
  const content = result.content ?? result;
  let text = '';
  if (Array.isArray(content)) {
    text = content.map((block) => {
      if (!block || typeof block !== 'object') return String(block ?? '');
      if (block.type === 'text') return String(block.text ?? '');
      if (block.type === 'image') return `[image ${block.mimeType || 'image'}]`;
      if (block.type === 'resource') return '[resource]';
      if (block.type === 'audio') return '[audio]';
      return '';
    }).filter(Boolean).join('\n');
  } else if (typeof content === 'string') {
    text = content;
  } else {
    try { text = JSON.stringify(content); } catch { text = String(content); }
  }
  if (result.isError && !text) text = '工具返回了错误';
  if (text.length <= limit) return text;
  return text.slice(0, limit - 1) + '…';
}

export function compactError(error) {
  const message = error instanceof Error ? error.message : String(error ?? '未知错误');
  return redact(message).slice(0, 4000);
}

export function redact(value) {
  let text = String(value ?? '');
  text = text.replace(/(Bearer\s+)[A-Za-z0-9._~+/=-]{8,}/gi, '$1[redacted]');
  text = text.replace(/\bsk-[A-Za-z0-9_-]{8,}\b/g, '[redacted]');
  text = text.replace(/((?:api[_-]?key|token|secret|password)\s*[=:]\s*)[^\s,;]+/gi, '$1[redacted]');
  return text;
}

export function jsonSafe(value) {
  try {
    return JSON.parse(JSON.stringify(value));
  } catch {
    return {};
  }
}

export function logStderr(...parts) {
  const line = parts.map((part) => (
    typeof part === 'string' ? part : JSON.stringify(jsonSafe(part))
  )).join(' ');
  process.stderr.write(`[pi-runtime] ${redact(line)}\n`);
}
