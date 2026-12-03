import { expect, test } from '@playwright/test';

const LONG_TITLE = '这是一个极其冗长的 Agent 对话标题用于复现标题行溢出并挤压右侧时间戳的问题';
const LONG_PREVIEW = '## 已发生的情况 | job | 状态 | 结果 | --- | --- | --- | 超级长串ABCXYZ0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ';

test('keeps long conversation titles and previews inside the sidebar', async ({ page }) => {
  for (const viewport of [{ width: 1440, height: 900 }, { width: 390, height: 844 }]) {
    await page.setViewportSize(viewport);
    await page.goto('/#/preview/agent');

    const rail = page.locator('aside[aria-label="Agent 对话列表"]');
    const item = rail.locator('button').filter({ has: page.locator('p') }).first();
    await expect(item).toBeVisible();

    await item.evaluate((element, { title, preview }) => {
      const strong = element.querySelector('strong');
      const paragraph = element.querySelector('p');
      if (!strong || !paragraph) throw new Error('conversation list markup changed');
      strong.textContent = title;
      paragraph.textContent = preview;
      const when = strong.parentElement?.querySelector('span');
      if (when) when.textContent = '16:28';
    }, { title: LONG_TITLE, preview: LONG_PREVIEW });

    const layout = await item.evaluate((element) => {
      const strong = element.querySelector('strong');
      const paragraph = element.querySelector('p');
      const aside = element.closest('aside');
      if (!strong || !paragraph || !aside) throw new Error('conversation list markup changed');
      const top = strong.parentElement as HTMLElement;
      const when = top.querySelector('span') as HTMLElement;
      const meta = paragraph.nextElementSibling as HTMLElement;
      const badge = meta.lastElementChild as HTMLElement;
      const itemRect = element.getBoundingClientRect();
      const railRect = aside.getBoundingClientRect();
      const titleStyle = getComputedStyle(strong);
      const previewStyle = getComputedStyle(paragraph);
      const badgeStyle = getComputedStyle(badge);

      return {
        itemClientWidth: element.clientWidth,
        itemScrollWidth: element.scrollWidth,
        itemRight: itemRect.right,
        railClientWidth: aside.clientWidth,
        railScrollWidth: aside.scrollWidth,
        railRight: railRect.right,
        titleWidth: strong.clientWidth,
        titleScrollWidth: strong.scrollWidth,
        titleFlexShrink: titleStyle.flexShrink,
        titleMinWidth: titleStyle.minWidth,
        titleOverflow: titleStyle.textOverflow,
        titleWhiteSpace: titleStyle.whiteSpace,
        timestampRight: when.getBoundingClientRect().right,
        badgeRight: badge.getBoundingClientRect().right,
        badgeFlex: badgeStyle.flex,
        previewClientWidth: paragraph.clientWidth,
        previewScrollWidth: paragraph.scrollWidth,
        previewWordBreak: previewStyle.wordBreak,
        previewOverflowWrap: previewStyle.overflowWrap,
        previewLineClamp: previewStyle.webkitLineClamp,
      };
    });

    expect(layout.itemScrollWidth, `item overflow at ${viewport.width}px`).toBeLessThanOrEqual(layout.itemClientWidth + 1);
    expect(layout.railScrollWidth, `rail overflow at ${viewport.width}px`).toBeLessThanOrEqual(layout.railClientWidth + 1);
    expect(layout.itemRight).toBeLessThanOrEqual(layout.railRight + 1);
    expect(layout.timestampRight).toBeLessThanOrEqual(layout.railRight + 1);
    expect(layout.badgeRight).toBeLessThanOrEqual(layout.railRight + 1);
    expect(layout.badgeFlex).toBe('0 0 auto');

    expect(layout.titleFlexShrink).toBe('1');
    expect(layout.titleMinWidth).toBe('0px');
    expect(layout.titleOverflow).toBe('ellipsis');
    expect(layout.titleWhiteSpace).toBe('nowrap');
    if (viewport.width === 1440) {
      expect(layout.titleScrollWidth).toBeGreaterThan(layout.titleWidth);
    }

    expect(layout.previewScrollWidth, `preview overflow at ${viewport.width}px`).toBeLessThanOrEqual(layout.previewClientWidth + 1);
    expect(layout.previewWordBreak).toBe('break-word');
    expect(layout.previewOverflowWrap).toBe('anywhere');
    expect(layout.previewLineClamp).toBe('2');
  }
});
