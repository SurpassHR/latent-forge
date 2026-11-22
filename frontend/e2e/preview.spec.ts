import { expect, test } from '@playwright/test';

test('walks the full interactive design preview', async ({ page }) => {
  const errors: string[] = [];
  page.on('console', (message) => {
    if (message.type() === 'error') errors.push(message.text());
  });
  await page.goto('/#/preview/library');
  await expect(page.getByRole('heading', { name: '数据集库' })).toBeVisible();
  await expect(page.getByText('设计预览')).toBeVisible();

  await page.getByRole('button', { name: '立即审核' }).click();
  await expect(page.getByRole('heading', { name: '审核与裁剪' })).toBeVisible();
  await expect(page.getByText('12 张待审核')).toBeVisible();

  await page.getByRole('button', { name: '完成裁剪遍' }).click();
  await expect(page.getByRole('button', { name: '确认并开始打标' })).toBeEnabled();
  await page.getByRole('button', { name: '确认并开始打标' }).click();
  await expect(page.getByRole('heading', { name: '打标' })).toBeVisible();
  await expect(page.getByText('18 / 18 已打标')).toBeVisible();

  await page.getByRole('button', { name: '放大', exact: true }).click();
  await expect(page.getByRole('heading', { name: '等比放大' })).toBeVisible();
  await page.getByRole('button', { name: '组装与导出', exact: true }).click();
  await expect(page.getByRole('heading', { name: '组装与导出' })).toBeVisible();
  await expect(page.getByText('训练包可用')).toBeVisible();

  expect(errors).toEqual([]);
});

test('multi-selects review items from the tile checkbox', async ({ page }) => {
  await page.goto('/#/preview/library');
  await page.getByRole('button', { name: '立即审核' }).click();
  await page.getByRole('button', { name: '选择 preview_001.jpg', exact: true }).click();
  await page.getByRole('button', { name: '选择 preview_003.jpg', exact: true }).click();
  await expect(page.getByText('已选 2 张')).toBeVisible();
  await expect(page.getByRole('button', { name: '排除 2' })).toBeVisible();
  await page.getByRole('button', { name: '清空选择' }).click();
  await expect(page.getByText('当前 3 / 12')).toBeVisible();
});

test('shows the image resolution below a review preview', async ({ page }) => {
  await page.goto('/#/preview/library');
  await page.getByRole('button', { name: '立即审核' }).click();
  const tile = page.locator('article').first();
  await tile.hover();
  await tile.getByRole('button', { name: '预览', exact: true }).click();
  await expect(page.getByRole('dialog')).toBeVisible();
  await expect(page.getByText('1200 × 1500 px', { exact: true })).toBeVisible();
});

test('toggles and remembers the light theme', async ({ page }) => {
  await page.goto('/#/library');
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark');
  await page.getByRole('button', { name: '切换为亮色主题' }).click();
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'light');
  await page.reload();
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'light');
  await expect(page.getByRole('button', { name: '切换为暗色主题' })).toBeVisible();
  await page.getByRole('button', { name: '切换为暗色主题' }).click();
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark');
});

test('opens a dataset from the library and uses its internal pipeline', async ({ page }) => {
  await page.goto('/#/preview/library');
  const rail = page.getByRole('complementary', { name: '流水线导航' });
  await expect(rail.getByRole('button')).toHaveCount(3);
  await expect(rail.getByRole('button', { name: /审核与裁剪/ })).toHaveCount(0);

  await page.getByRole('button', { name: '打开 ayaka_portrait' }).click();
  await expect(page).toHaveURL(/#\/preview\/project\/ayaka_portrait\/caption$/);
  await expect(page.getByText('数据集流水线')).toBeVisible();

  await page.getByRole('button', { name: /审核与裁剪/ }).click();
  await expect(page).toHaveURL(/#\/preview\/project\/ayaka_portrait\/curate$/);
  await expect(page.getByRole('heading', { name: '审核与裁剪', exact: true })).toBeVisible();
});

test('does not navigate away while a collection is running', async ({ page }) => {
  await page.goto('/#/preview/collect');
  await page.getByRole('button', { name: '开始采集' }).click();
  await expect(page.getByText('LIVE RUN')).toBeVisible();
  await expect(page).toHaveURL(/#\/preview\/collect$/);
  await expect(page.getByRole('button', { name: /审核 12 张/ })).toBeVisible({ timeout: 5_000 });
  await expect(page).toHaveURL(/#\/preview\/collect$/);
});

test('crops a finished dataset and jumps with the command palette', async ({ page }) => {
  await page.goto('/#/preview/project/moonlit_anime/curate');
  await expect(page.getByText('数据集原图', { exact: true })).toBeVisible();
  await page.getByRole('button', { name: '裁剪当前' }).click();
  await expect(page.getByRole('heading', { name: '裁剪设置' })).toBeVisible();
  await page.getByRole('button', { name: '保存裁剪' }).click();
  await expect(page.getByText(/已裁剪/)).toBeVisible();

  await page.getByRole('button', { name: /搜索与操作/ }).click();
  await page.getByPlaceholder('搜索数据集或跳转阶段…').fill('ayaka');
  await page.getByRole('option', { name: /ayaka_portrait/ }).click();
  await expect(page.getByRole('heading', { name: '打标' })).toBeVisible();
});

test('returns an unbuilt collection from captioning to the review gate', async ({ page }) => {
  await page.goto('/#/preview/project/kaede_v3/caption');
  await expect(page.getByText('这批素材还没有经过人工审核')).toBeVisible();
  await expect(page.getByRole('button', { name: '开始打标' })).toHaveCount(0);

  await page.getByRole('button', { name: '返回人工审核' }).click();
  await expect(page.getByRole('heading', { name: '审核与裁剪' })).toBeVisible();
  await expect(page.getByText('9 张待审核')).toBeVisible();
  await expect(page.getByRole('button', { name: '完成裁剪遍' })).toBeVisible();
});

test('does not start captioning while the batch is still at review', async ({ page }) => {
  await page.goto('/#/preview/project/miku_stage_02/caption');
  await expect(page.getByText('这批素材正在等待人工审核')).toBeVisible();
  await expect(page.getByRole('button', { name: '去审核', exact: true })).toBeVisible();
  await expect(page.getByRole('button', { name: '开始打标' })).toHaveCount(0);
});

test('queues a preview training run from the project train page', async ({ page }) => {
  await page.goto('/#/preview/project/moonlit_anime/train');
  await expect(page.getByRole('heading', { name: '训练', exact: true })).toBeVisible();
  await expect(page.getByText('Fizgig 在线')).toBeVisible();

  await page.getByRole('button', { name: '连接设置' }).click();
  await expect(page.getByRole('dialog', { name: '连接 Modal Fizgig' })).toBeVisible();
  await page.getByRole('button', { name: '取消' }).click();

  await page.getByRole('button', { name: '加入测试队列' }).click();
  await expect(page).toHaveURL(/#\/preview\/train$/);
  await expect(page.getByRole('heading', { level: 1, name: '训练队列' })).toBeVisible();
  await expect(page.getByText('miku_stage_02').first()).toBeVisible();
  await expect(page.getByText('测试完成 · 待确认')).toBeVisible();
});

test('reviews a test run and queues the formal training', async ({ page }) => {
  await page.goto('/#/preview/train');
  await expect(page.getByRole('heading', { level: 1, name: '训练队列' })).toBeVisible();
  await expect(page.getByText('moonlit_anime').first()).toBeVisible();
  await expect(page.getByText('测试完成 · 待确认')).toBeVisible();

  await page.getByRole('button', { name: '查看样例' }).first().click();
  await expect(page.getByRole('dialog')).toBeVisible();
  await expect(page.getByRole('img', { name: /miku_stage_02_test_e000002/ }).first()).toBeVisible();
  await page.keyboard.press('Escape');

  await page.getByRole('button', { name: '通过测试，排正式训练' }).click();
  await expect(page.getByRole('dialog', { name: '通过测试，安排正式训练' })).toBeVisible();
  await page.getByRole('button', { name: '加入正式队列' }).click();
  await expect(page.getByText('测试已通过')).toBeVisible();
});

test('runs a tool-backed agent conversation from the header entry', async ({ page }) => {
  await page.goto('/#/preview/library');
  await page.getByRole('button', { name: /Agent/ }).click();
  await expect(page.getByRole('heading', { name: '任务助手' })).toBeVisible();
  await expect(page.getByText('把数据集任务交给 agent')).toBeVisible();
  await page.getByRole('button', { name: '列出本地数据集并说明缺什么' }).click();
  await expect(page.getByText('ldp_list_datasets')).toBeVisible();
  await expect(page.getByRole('heading', { name: '工作区检查' })).toBeVisible({ timeout: 4_000 });
  await expect(page.getByRole('listitem').filter({ hasText: '待审核' })).toBeVisible();
  await expect(page.getByPlaceholder('描述你想让 agent 完成的数据集任务…')).toBeEnabled();
});

for (const viewport of [{ width: 1024, height: 768 }, { width: 390, height: 844 }]) {
  test(`keeps the workspace usable at ${viewport.width}px`, async ({ page }) => {
    await page.setViewportSize(viewport);
    await page.goto('/#/preview/library');
    await expect(page.getByRole('heading', { name: '数据集库' })).toBeVisible();
    await expect(page.getByRole('button', { name: '采集', exact: true })).toBeVisible();
    await expect(page.getByRole('heading', { name: '数据集生产台' })).toHaveCount(0);
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth + 1);
    expect(overflow).toBe(false);
    await page.screenshot({ path: `test-results/library-${viewport.width}.png`, fullPage: false });

    await page.goto('/#/preview/project/moonlit_anime/package');
    for (const label of ['审核与裁剪', '打标', '放大', '组装与导出']) {
      await expect(page.getByRole('button', { name: label, exact: true })).toBeVisible();
    }
    await page.getByRole('button', { name: '显示设置' }).click();
    await expect(page.getByRole('heading', { name: '训练包控制台' })).toBeVisible();
    await page.getByRole('button', { name: '收起检查器' }).click();
    await expect(page.getByRole('heading', { name: '训练包控制台' })).toHaveCount(0);
    await page.getByRole('button', { name: /Agent/ }).click();
    await expect(page.getByRole('heading', { name: '任务助手' })).toBeVisible();

    await page.goto('/#/preview/train');
    await expect(page.getByRole('heading', { level: 1, name: '训练队列' })).toBeVisible();
    const queueOverflow = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth + 1);
    expect(queueOverflow).toBe(false);
  });
}
