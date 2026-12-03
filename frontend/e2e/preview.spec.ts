import { expect, test, type Page } from '@playwright/test';

async function sampleAgentDock(page: Page, durationMs: number) {
  return page.evaluate((duration) => new Promise<Array<{ width: number; height: number }>>((resolve) => {
    const dock = document.querySelector<HTMLElement>('[data-testid="agent-dock"]');
    if (!dock) {
      resolve([]);
      return;
    }
    const start = performance.now();
    const samples: Array<{ width: number; height: number }> = [];
    const tick = () => {
      const style = getComputedStyle(dock);
      samples.push({
        width: Number.parseFloat(style.width),
        height: Number.parseFloat(style.height),
      });
      if (performance.now() - start < duration) requestAnimationFrame(tick);
      else resolve(samples);
    };
    requestAnimationFrame(tick);
  }), durationMs);
}

test('walks the full interactive design preview', async ({ page }) => {
  const errors: string[] = [];
  page.on('console', (message) => {
    if (message.type() === 'error') errors.push(message.text());
  });
  await page.goto('/#/preview/library');
  await expect(page.getByRole('heading', { name: '数据集库' })).toBeVisible();
  await expect(page.getByText('设计预览')).toBeVisible();

  await page.getByRole('button', { name: '立即审核' }).click();
  await expect(page.getByRole('heading', { name: '审核', exact: true })).toBeVisible();
  await expect(page.getByText('12 张待审核')).toBeVisible();

  await page.getByRole('button', { name: '完成审核，去放大' }).click();
  await expect(page.getByRole('heading', { name: '等比放大' })).toBeVisible();
  await page.getByRole('button', { name: '开始等比放大' }).click();
  await expect(page.getByText('实时结果')).toBeVisible();
  await expect(page.getByText('3 张已产出')).toBeVisible({ timeout: 5_000 });
  await page.getByRole('button', { name: '去裁剪' }).click();
  await expect(page.getByRole('heading', { name: '裁剪放大图' })).toBeVisible();
  await page.getByRole('button', { name: '完成裁剪遍' }).click();
  await expect(page.getByRole('heading', { name: '打标' })).toBeVisible();
  await expect(page.getByText('18 / 18 已打标')).toBeVisible();
  await page.getByRole('button', { name: '组装与导出', exact: true }).click();
  await expect(page.getByRole('heading', { name: '组装与导出' })).toBeVisible();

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

test('organizes review images into virtual folders with batch move, drag, and filtering', async ({ page }, testInfo) => {
  await page.goto('/#/preview/library');
  await page.getByRole('button', { name: '立即审核' }).click();
  await expect(page.getByText('12 张待审核')).toBeVisible();

  await page.getByRole('button', { name: '新建虚拟文件夹' }).click();
  await page.getByLabel('文件夹名称').fill('角色近景');
  await page.getByRole('button', { name: '创建' }).click();
  await expect(page.getByRole('button', { name: '角色近景，0 张' })).toBeVisible();

  await page.getByRole('button', { name: '选择 preview_001.jpg', exact: true }).click();
  await page.getByRole('button', { name: '选择 preview_003.jpg', exact: true }).click();
  await page.getByLabel('批量移动到文件夹').selectOption({ label: '角色近景' });
  await expect(page.getByRole('button', { name: '角色近景，2 张' })).toBeVisible();

  const folderRow = page.getByRole('button', { name: '角色近景，2 张' }).locator('..');
  await page.getByTestId('review-tile-preview_002.jpg').dragTo(folderRow);
  await expect(page.getByRole('button', { name: '角色近景，3 张' })).toBeVisible();

  await page.getByRole('button', { name: '角色近景，3 张' }).click();
  await expect(page.getByTestId('review-tile-preview_001.jpg')).toBeVisible();
  await expect(page.getByTestId('review-tile-preview_002.jpg')).toBeVisible();
  await expect(page.getByTestId('review-tile-preview_003.jpg')).toBeVisible();
  await expect(page.getByTestId('review-tile-preview_004.jpg')).toHaveCount(0);
  await expect(page.getByRole('button', { name: '未分组 (Unfiled)，9 张' })).toBeVisible();

  await page.screenshot({
    path: testInfo.outputPath('review-virtual-folders.png'),
    fullPage: true,
  });
});

test('duplicates a review image and keeps it in the current gallery', async ({ page }, testInfo) => {
  await page.goto('/#/preview/library');
  await page.getByRole('button', { name: '立即审核' }).click();
  await expect(page.getByText('12 张待审核')).toBeVisible();

  const tile = page.locator('article').first();
  await tile.hover();
  await tile.getByRole('button', { name: 'Duplicate' }).click();

  await expect(page.getByText(/已复制 preview_001\.jpg → 0000\.jpg/)).toBeVisible();
  await expect(page.getByText('13 张待审核')).toBeVisible();
  await expect(page.getByText('0000.jpg', { exact: true })).toBeVisible();
  await page.screenshot({
    path: testInfo.outputPath('review-duplicate.png'),
    fullPage: true,
  });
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
  await expect(page.locator('html')).toHaveAttribute('data-studio-theme', 'dark');
  await page.getByRole('button', { name: '切换为亮色主题' }).click();
  await expect(page.locator('html')).toHaveAttribute('data-studio-theme', 'light');
  await page.reload();
  await expect(page.locator('html')).toHaveAttribute('data-studio-theme', 'light');
  await expect(page.getByRole('button', { name: '切换为暗色主题' })).toBeVisible();
  await page.getByRole('button', { name: '切换为暗色主题' }).click();
  await expect(page.locator('html')).toHaveAttribute('data-studio-theme', 'dark');
});

test('opens a dataset from the library and uses its internal pipeline', async ({ page }) => {
  await page.goto('/#/preview/library');
  const rail = page.getByRole('navigation', { name: '流水线导航' });
  await expect(rail.getByRole('button')).toHaveCount(4);
  await expect(rail.getByRole('button', { name: /审核/ })).toHaveCount(0);

  await page.getByRole('button', { name: '打开 ayaka_portrait' }).click();
  await expect(page).toHaveURL(/#\/preview\/project\/ayaka_portrait\/caption$/);
  await expect(page.getByText('数据集流水线')).toBeVisible();

  await page.getByRole('button', { name: '审核', exact: true }).click();
  await expect(page).toHaveURL(/#\/preview\/project\/ayaka_portrait\/curate$/);
  await expect(page.getByRole('heading', { name: '审核', exact: true })).toBeVisible();
});

test('shows Agent workflows and resumes a test approval', async ({ page }) => {
  await page.goto('/#/preview/workflows');
  await expect(page.getByRole('heading', { level: 1, name: '工作流' })).toBeVisible();
  await expect(page.getByRole('button', { name: '打开工作流 miku_stage_02' })).toBeVisible();

  await page.getByRole('button', { name: '打开工作流 miku_stage_02' }).click();
  await expect(page.getByRole('button', { name: '人工确认 · waiting' })).toBeVisible();
  await expect(page.getByRole('button', { name: '测试训练 · done' })).toBeVisible();
  await page.getByRole('button', { name: '查看样例并确认' }).click();
  await expect(page.getByRole('dialog', { name: /miku_stage_02 · 测试样例/ })).toBeVisible();
  await expect(page.getByRole('img', { name: /miku_stage_02_test_e000002/ }).first()).toBeVisible();
  await page.getByRole('button', { name: '通过测试，安排正式训练' }).click();
  await expect(page.getByRole('button', { name: '正式训练 · running' })).toBeVisible();
});

test('links a waiting review workflow to the dataset curate page', async ({ page }) => {
  await page.goto('/#/preview/workflows');
  await page.getByRole('button', { name: '打开工作流 moonlit_anime' }).click();
  await expect(page.getByRole('button', { name: '人工审核 · waiting' })).toBeVisible();
  await page.getByRole('button', { name: '前往审核' }).first().click();
  await expect(page).toHaveURL(/#\/preview\/project\/moonlit_anime\/curate$/);
  await expect(page.getByRole('heading', { name: '审核', exact: true })).toBeVisible();
});

test('switches an invalid Agent model from Provider settings', async ({ page }) => {
  await page.goto('/#/preview/library');
  await page.getByLabel('Provider 与模型设置').click();
  await expect(page).toHaveURL(/#\/preview\/settings$/);
  await expect(page.getByRole('heading', { level: 1, name: 'Provider & Models' })).toBeVisible();
  await expect(page.getByText('当前默认模型不可用')).toBeVisible();
  await expect(page.getByRole('button', { name: 'GPT-5.6-Terra gpt-5.6-terra 272k ctx 发现' })).toBeVisible();
  await page.getByRole('button', { name: /GPT-5.6-Terra/ }).click();
  await page.getByRole('button', { name: '设为默认' }).click();
  await expect(page.getByText('默认 Provider / Model 已保存')).toBeVisible();
  await expect(page.getByLabel('Provider 与模型设置')).toContainText('gpt-5.6-terra');

  await page.getByRole('button', { name: /Local Responses/ }).click();
  await expect(page.getByRole('heading', { level: 2, name: 'Local Responses' })).toBeVisible();
  await expect(page.getByText('Local Manual Model')).toBeVisible();
});

test('switches the current Agent model from the conversation panel', async ({ page }) => {
  await page.goto('/#/preview/library');
  await page.getByRole('button', { name: '打开 Agent 助手' }).click();
  await page.getByRole('button', { name: '更多 Agent 选项' }).click();
  const picker = page.getByLabel('临时会话模型');
  await expect(picker).toBeVisible();
  await expect(picker).toHaveValue('google-antigravity/gemini-4-argon');
  await picker.selectOption('gpt-5.6-terra');
  await expect(page.getByLabel('Provider 与模型设置')).toContainText('gpt-5.6-terra');
});

test('opens a saved Agent conversation from the sidebar', async ({ page }) => {
  await page.goto('/#/preview/library');
  await page.getByRole('button', { name: 'Agent 对话' }).click();
  await expect(page).toHaveURL(/#\/preview\/agent$/);
  await expect(page.getByRole('heading', { level: 1, name: 'Agent 对话' })).toBeVisible();
  await expect(page.getByRole('textbox', { name: 'Agent 指令' })).toBeVisible();

  await page.getByRole('button', { name: /检查工作区状态/ }).click();
  await expect(page).toHaveURL(/#\/preview\/agent\/preview-agent-saved$/);
  await expect(page.getByRole('heading', { level: 2, name: '检查工作区状态' })).toBeVisible();
  await expect(page.getByRole('textbox', { name: 'Agent 指令' })).toBeVisible();
  await expect(page.getByRole('textbox', { name: 'Agent 对话输入' })).toHaveCount(0);
});

test('does not navigate away while a collection is running', async ({ page }) => {
  await page.goto('/#/preview/collect');
  await page.getByRole('button', { name: '开始采集' }).click();
  await expect(page.getByText('LIVE RUN')).toBeVisible();
  await expect(page).toHaveURL(/#\/preview\/collect$/);
  await expect(page.getByRole('button', { name: /审核 12 张/ })).toBeVisible({ timeout: 5_000 });
  await expect(page).toHaveURL(/#\/preview\/collect$/);
});

test('crops an upscaled dataset and jumps with the command palette', async ({ page }) => {
  await page.goto('/#/preview/project/moonlit_anime/crop');
  await expect(page.getByRole('heading', { name: '裁剪放大图' })).toBeVisible();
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
  await expect(page.getByRole('heading', { name: '审核', exact: true })).toBeVisible();
  await expect(page.getByText('9 张待审核')).toBeVisible();
  await expect(page.getByRole('button', { name: '完成审核，去放大' })).toBeVisible();
});

test('does not start captioning while the batch is still at review', async ({ page }) => {
  await page.goto('/#/preview/project/miku_stage_02/caption');
  await expect(page.getByText('这批素材正在等待人工审核')).toBeVisible();
  await expect(page.getByRole('button', { name: '去审核', exact: true }).first()).toBeVisible();
  await expect(page.getByRole('button', { name: '开始打标' })).toHaveCount(0);
});

test('renames a dataset and updates its trigger from the config modal', async ({ page }) => {
  await page.goto('/#/preview/project/ayaka_portrait/package');
  await expect(page.getByRole('heading', { name: '组装与导出' })).toBeVisible();
  await page.getByRole('button', { name: '数据集配置' }).click();
  const modal = page.getByRole('dialog', { name: '数据集配置' });
  await expect(modal).toBeVisible();
  await modal.getByLabel('数据集名称').fill('ayaka_renamed');
  await modal.getByLabel('触发词').fill('ayaka_trigger');
  await modal.getByRole('button', { name: '保存配置' }).click();
  await expect(page).toHaveURL(/#\/preview\/project\/ayaka_renamed\/package$/);
  await expect(page.getByText('ayaka_trigger').first()).toBeVisible();
});

test('queues a preview training run from the project train page', async ({ page }) => {
  await page.goto('/#/preview/project/moonlit_anime/train');
  await expect(page.getByRole('heading', { name: '训练', exact: true })).toBeVisible();
  await expect(page.getByText('Fizgig 在线')).toBeVisible();

  await page.getByRole('button', { name: '启动配置' }).click();
  await expect(page.getByRole('dialog', { name: 'Modal 启动配置' })).toBeVisible();
  await page.getByRole('button', { name: '取消' }).click();

  await page.getByRole('button', { name: '清空' }).click();
  await page.getByRole('button', { name: 'AI 生成 4 条' }).click();
  await expect(page.getByText('4 条', { exact: true })).toBeVisible();
  await expect(page.getByRole('textbox', { name: '采样 prompts' })).toHaveValue(
    /moonlit, portrait in soft window light/,
  );

  await page.getByRole('button', { name: '加入测试队列' }).click();
  await expect(page).toHaveURL(/#\/preview\/train$/);
  await expect(page.getByRole('heading', { level: 1, name: '训练队列' })).toBeVisible();
  await expect(page.getByRole('button', { name: 'miku_stage_02 训练历史' })).toBeVisible();
  await expect(page.getByRole('button', { name: 'moonlit_anime 训练历史' })).toBeVisible();

  await page.getByRole('button', { name: 'miku_stage_02 训练历史' }).click();
  await expect(page).toHaveURL(/#\/preview\/train\/miku_stage_02$/);
  await expect(page.getByText('测试完成 · 待确认')).toBeVisible();
  await expect(page.getByText('2 prompts')).toBeVisible();

  await page.goto('/#/preview/train');
  await page.getByRole('button', { name: 'moonlit_anime 训练历史' }).click();
  await expect(page).toHaveURL(/#\/preview\/train\/moonlit_anime$/);
  const moonlitGroup = page.getByRole('region', { name: 'moonlit_anime 训练历史' });
  await expect(page.getByRole('heading', { level: 1, name: 'moonlit_anime' })).toBeVisible();
  await expect(moonlitGroup.getByText('训练历史')).toBeVisible();
  await expect(moonlitGroup.getByRole('article')).toHaveCount(2);
  await expect(moonlitGroup.getByText('2 个任务')).toBeVisible();
  await expect(moonlitGroup.getByText('4 prompts')).toBeVisible();
});

test('stops and restarts the Modal runtime from the queue', async ({ page }) => {
  await page.goto('/#/preview/train');
  await expect(page.getByText('已就绪').first()).toBeVisible();

  await page.getByRole('button', { name: '停止并释放' }).click();
  const confirm = page.getByRole('dialog', { name: '停止 Modal 并释放 GPU？' });
  await expect(confirm).toBeVisible();
  await confirm.getByRole('button', { name: '停止并释放' }).click();
  await expect(page.getByText('已停止').first()).toBeVisible();

  await page.getByRole('button', { name: /启动 Modal \+ Fizgig/ }).first().click();
  await expect(page.getByText(/部署中|Fizgig 启动中/).first()).toBeVisible();
  await expect(page.getByText('已就绪').first()).toBeVisible({ timeout: 8_000 });
});

test('shows the backend control page and split settings panels', async ({ page }) => {
  await page.goto('/#/preview/runtimes');
  await expect(page.getByRole('heading', { level: 1, name: '后端控制' })).toBeVisible();
  await expect(page.getByText('训练后端').first()).toBeVisible();
  await expect(page.getByText('放大后端').first()).toBeVisible();
  await expect(page.getByText('打标后端').first()).toBeVisible();

  const providerCard = page.locator('section').filter({ hasText: 'PROVIDER / AGENT + 生成' });
  await expect(providerCard.getByText('可用').first()).toBeVisible();
  await expect(providerCard.getByText('127.0.0.1:10100/v1')).toBeVisible();
  await expect(providerCard.getByRole('button', { name: '检测' })).toBeVisible();

  await providerCard.getByRole('button', { name: '检测' }).click();
  await expect(page.getByText(/Provider 可用/)).toBeVisible();

  await page.getByRole('button', { name: '工作台设置' }).click();
  await page.getByRole('tab', { name: 'Fizgig 训练' }).click();
  await expect(page.getByLabel('SSH host')).toBeVisible();
  await expect(page.getByRole('button', { name: '新增实例' }).first()).toBeVisible();
  await page.getByRole('tab', { name: 'Modal 启动' }).click();
  await expect(page.getByText('Agent 唤醒实例')).toBeVisible();
  // The launch config is edited in the panel, not in a second dialog.
  await expect(page.getByLabel('modal-fizgig 目录')).toBeVisible();
  await expect(page.getByRole('button', { name: '保存启动配置' })).toBeVisible();
  await expect(page.getByRole('dialog', { name: 'Modal 启动配置' })).toHaveCount(0);
  await expect(page.getByRole('button', { name: '新增实例' }).first()).toBeVisible();
  await page.getByRole('tab', { name: '放大后端' }).click();
  await expect(page.getByLabel('T4 短边上限')).toBeVisible();
  await expect(page.getByRole('button', { name: '新增实例' }).first()).toBeVisible();
  await page.getByRole('tab', { name: '打标后端' }).click();
  await expect(page.getByLabel('打标方式')).toBeVisible();
  // Switching to the OpenAI-compatible backend exposes the Provider picker,
  // which borrows the endpoint and key from Provider & Models.
  await page.getByLabel('打标方式').selectOption('openai');
  await expect(page.getByLabel('Provider')).toBeVisible();
  await expect(page.getByLabel('API Key')).toBeVisible();
  await page.getByLabel('Provider').selectOption('command_code');
  // 检测 must keep the picked provider: it saves the pending edit before probing.
  await page.getByRole('dialog').getByRole('button', { name: '检测', exact: true }).first().click();
  await expect(page.getByLabel('Provider')).toHaveValue('command_code');
  await expect(page.getByLabel('API Key')).toHaveCount(0);
  await expect(page.getByText(/地址与密钥在运行时从 Provider 解析/)).toBeVisible();
  await expect(page.getByRole('button', { name: '新增实例' }).first()).toBeVisible();
});

test('reviews a test run and queues the formal training', async ({ page }) => {
  await page.goto('/#/preview/train/miku_stage_02');
  await expect(page.getByRole('heading', { level: 1, name: 'miku_stage_02' })).toBeVisible();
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

test('queues a checkpoint continuation without changing the running job', async ({ page }) => {
  await page.goto('/#/preview/train/moonlit_anime');
  const card = page.locator('article').filter({ hasText: 'moonlit_anime' }).first();
  await expect(card).toContainText('12 epochs');
  await card.getByRole('button', { name: '续训', exact: true }).click();
  await expect(page.getByRole('dialog', { name: '从 checkpoint 续训' })).toBeVisible();
  await expect(page.getByLabel('续训后的总 Epochs')).toHaveValue('18');
  await page.getByRole('button', { name: '加入续训队列' }).click();
  await expect(page.getByText('从上一 run 续训到 18 epochs')).toBeVisible();
  await expect(card).toContainText('12 epochs');
});

test('recovers samples and LoRA files for a finished run', async ({ page }) => {
  await page.goto('/#/preview/train/chibi_sprite_sheet');
  const card = page.locator('article').filter({ hasText: 'chibi_sprite_sheet' }).first();
  await expect(card).toContainText('已完成');
  await card.getByRole('button', { name: '恢复产物' }).click();
  await expect(card.getByText('正式训练 LoRA')).toBeVisible();
  await expect(card.getByText('chibi_sprite_sheet.safetensors')).toBeVisible();
  await expect(card.getByText('3 张样例 · 查看')).toBeVisible();
});

test('opens a training job detail with timings and speed', async ({ page }) => {
  await page.goto('/#/preview/train/chibi_sprite_sheet');
  const card = page.locator('article').filter({ hasText: 'chibi_sprite_sheet' }).first();
  await card.click({ position: { x: 420, y: 30 } });
  const modal = page.getByRole('dialog', { name: '训练任务详情' });
  await expect(modal).toBeVisible();
  await expect(modal.getByText('Modal 最近启动耗时')).toBeVisible();
  await expect(modal.getByText('训练耗时')).toBeVisible();
  await expect(modal.getByText('3.2 s/it · 0.31 it/s')).toBeVisible();
  await expect(modal.getByText('fr_chibi')).toBeVisible();
});

test('opens a sample image detail from a training job', async ({ page }) => {
  await page.goto('/#/preview/train/miku_stage_02');
  const card = page.locator('article').filter({ hasText: 'miku_stage_02' }).first();
  await card.getByRole('button', { name: '详情', exact: true }).click();
  const jobModal = page.getByRole('dialog', { name: '训练任务详情' });
  await jobModal.getByRole('button', { name: /图片详情/ }).first().click();
  const sampleModal = page.getByRole('dialog', { name: /样例图/ });
  await expect(sampleModal).toBeVisible();
  await expect(sampleModal.getByText('1200 × 1500 px', { exact: true }).first()).toBeVisible();
  await expect(sampleModal.getByText('miku_stage, portrait')).toBeVisible();
  await expect(sampleModal.getByText(/miku_stage_02_test_e000001/)).toBeVisible();
});

test('opens a sample image detail directly from queue thumbnails', async ({ page }) => {
  await page.goto('/#/preview/train/miku_stage_02');
  const card = page.locator('article').filter({ hasText: 'miku_stage_02' }).first();
  await card.getByRole('button', { name: /图片详情/ }).first().click();
  const sampleModal = page.getByRole('dialog', { name: /样例图/ });
  await expect(sampleModal).toBeVisible();
  await expect(sampleModal.getByText(/miku_stage_02_test_e000/)).toBeVisible();
});

test('expands the agent composer on hover', async ({ page }) => {
  await page.goto('/#/preview/library');
  await page.getByRole('button', { name: '打开 Agent 助手' }).hover();
  await expect(page.getByLabel('Agent 指令')).toBeVisible();
  await page.mouse.move(10, 10);
  await expect(page.getByLabel('Agent 指令')).toHaveCount(0, { timeout: 2_000 });
});

test('springs the agent dock from the capsule into the composer and back', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.goto('/#/preview/library');
  const launch = page.locator('button[aria-label="打开 Agent 助手"]');
  const dock = page.getByTestId('agent-dock');
  await expect(dock).toHaveAttribute('data-state', 'closed');

  const collapsed = await dock.evaluate((element) => {
    const style = getComputedStyle(element);
    return {
      width: style.width,
      height: style.height,
      animationName: style.animationName,
      transitionProperty: style.transitionProperty,
      transitionDuration: style.transitionDuration,
    };
  });
  expect(collapsed.width).toBe('66px');
  expect(collapsed.height).toBe('34px');
  expect(collapsed.animationName).toBe('none');
  expect(collapsed.transitionProperty).toContain('width');
  expect(collapsed.transitionProperty).toContain('height');
  expect(Number.parseFloat(collapsed.transitionDuration)).toBeGreaterThan(0.3);

  const expanding = sampleAgentDock(page, 650);
  await page.waitForTimeout(20);
  await launch.hover();
  const expandSamples = await expanding;
  expect(expandSamples.some(({ width }) => width > 66 && width < 760)).toBe(true);
  expect(expandSamples.some(({ width }) => width > 765)).toBe(true);
  expect(expandSamples.at(-1)?.width).toBeCloseTo(760, 0);

  await expect(dock).toHaveAttribute('data-state', 'open');
  const composer = page.getByRole('region', { name: 'Agent 临时会话' });
  await expect(composer).toBeVisible();
  await expect(launch).toHaveCSS('opacity', '0');

  const collapsing = sampleAgentDock(page, 700);
  await page.keyboard.press('Escape');
  const collapseSamples = await collapsing;
  expect(collapseSamples.some(({ width }) => width > 66 && width < 760)).toBe(true);
  expect(collapseSamples.some(({ width }) => width < 66)).toBe(true);
  expect(collapseSamples.at(-1)?.width).toBeCloseTo(66, 0);

  await expect(composer).toHaveCount(0, { timeout: 2_000 });
  await expect(dock).toHaveAttribute('data-state', 'closed');
  await expect(launch).toBeVisible();
  await expect(launch).toHaveCSS('opacity', '1');
});

test('runs a temporary tool-backed agent conversation from the bottom dock', async ({ page }) => {
  await page.goto('/#/preview/library');
  await page.getByRole('button', { name: '打开 Agent 助手' }).click();
  await expect(page.getByLabel('Agent 指令')).toBeVisible();
  await expect(page.getByText('临时会话', { exact: true })).toBeVisible();
  await page.getByLabel('Agent 指令').fill('列出本地数据集并说明缺什么');
  await page.getByRole('button', { name: '发送 Agent 请求' }).click();
  await expect(page.getByText(/正在调用|Agent 正在思考/)).toBeVisible();
  await expect(page.getByRole('region', { name: 'Agent 输出' })).toBeVisible({ timeout: 5_000 });
  await expect(page.getByRole('heading', { name: '工作区检查' })).toBeVisible();
  await expect(page.getByRole('listitem').filter({ hasText: '待审核' })).toBeVisible();
  await page.getByRole('button', { name: /执行过程/ }).click();
  await expect(page.getByText('ldp_list_datasets')).toBeVisible();
  await expect(page.getByLabel('Agent 指令')).toBeEnabled();
});

test('keeps the temporary agent conversation across page switches', async ({ page }) => {
  await page.goto('/#/preview/library');
  await page.getByRole('button', { name: '打开 Agent 助手' }).click();
  await page.getByLabel('Agent 指令').fill('列出本地数据集并说明缺什么');
  await page.getByRole('button', { name: '发送 Agent 请求' }).click();
  await expect(page.getByRole('region', { name: 'Agent 输出' })).toBeVisible({ timeout: 5_000 });

  await page.getByRole('button', { name: '采集', exact: true }).click();
  await expect(page).toHaveURL(/#\/preview\/collect$/);
  await page.getByRole('button', { name: '打开 Agent 助手' }).hover();
  await expect(page.getByRole('region', { name: 'Agent 输出' })).toBeVisible();
  await expect(page.getByRole('heading', { name: '工作区检查' })).toBeVisible();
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
    for (const label of ['审核', '放大', '裁剪', '打标', '组装与导出']) {
      await expect(page.getByRole('button', { name: label, exact: true })).toBeVisible();
    }
    await expect(page.getByText('训练包控制台')).toBeVisible();
    await expect(page.getByRole('button', { name: '训练包控制台' })).toHaveCount(0);
    await page.getByRole('button', { name: '打开 Agent 助手' }).click();
    await expect(page.getByRole('region', { name: 'Agent 临时会话' })).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(page.getByRole('region', { name: 'Agent 临时会话' })).toHaveCount(0);

    await page.goto('/#/preview/train');
    await expect(page.getByRole('heading', { level: 1, name: '训练队列' })).toBeVisible();
    const queueOverflow = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth + 1);
    expect(queueOverflow).toBe(false);

    await page.goto('/#/preview/workflows');
    await expect(page.getByRole('heading', { level: 1, name: '工作流' })).toBeVisible();
    const workflowOverflow = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth + 1);
    expect(workflowOverflow).toBe(false);
    await page.getByRole('button', { name: '打开工作流 miku_stage_02' }).click();
    await expect(page.getByRole('button', { name: '人工确认 · waiting' })).toBeVisible();
    const detailOverflow = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth + 1);
    expect(detailOverflow).toBe(false);
    await page.goto('/#/preview/settings');
    await expect(page.getByRole('heading', { level: 1, name: 'Provider & Models' })).toBeVisible();
    const settingsOverflow = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth + 1);
    expect(settingsOverflow).toBe(false);
  });
}
