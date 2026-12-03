import { describe, expect, it } from 'vitest';
import { markdownPreview } from './markdownPreview';

describe('markdownPreview', () => {
  it('removes heading and emphasis syntax', () => {
    expect(markdownPreview('## 已发生的情况\n\n**补齐完成！**')).toBe('已发生的情况 · 补齐完成！');
  });

  it('flattens table rows without exposing the separator syntax', () => {
    const markdown = [
      '| job | 状态 | 结果 |',
      '| --- | :-: | ---: |',
      '| forge | 完成 | 18/18 |',
    ].join('\n');

    expect(markdownPreview(markdown)).toBe('job · 状态 · 结果 · forge · 完成 · 18/18');
  });

  it('turns fenced and inline code into plain text', () => {
    expect(markdownPreview('```bash\nnpm test\n```\n\n运行 `npm run build`。'))
      .toBe('npm test · 运行 npm run build。');
  });

  it('uses link labels and image alt text without loading remote content', () => {
    expect(markdownPreview('[构建日志](https://example.com/build) ![状态图](https://example.com/a.png)'))
      .toBe('构建日志 状态图');
  });

  it('makes list and blockquote lines readable on one line', () => {
    expect(markdownPreview('- 第一项\n- 第二项\n\n> 后续建议')).toBe('第一项 · 第二项 · 后续建议');
  });

  it('strips raw HTML tags while keeping their text as inert content', () => {
    expect(markdownPreview('<img src=x onerror="alert(1)"><strong>完成</strong><script>不会执行</script>'))
      .toBe('完成 不会执行');
  });

  it('removes Markdown syntax when a server preview ends mid-construct', () => {
    expect(markdownPreview('**补齐完成\n\n查看[构建日志](https://example.com/buil'))
      .toBe('补齐完成 · 查看构建日志');
  });
});
