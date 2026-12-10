import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AgentMessageView } from './AgentTranscript';

describe('Agent model error', () => {
  it('shows suggestions and a model settings action without the raw provider retry noise', async () => {
    const user = userEvent.setup();
    const onOpenSettings = vi.fn();
    render(
      <AgentMessageView
        message={{
          id: 'err1', role: 'error', ts: 1,
          text: '当前模型未被 Provider 的账户或模型列表接受，请切换模型后重试',
          code: 'model_unavailable',
          suggestions: ['gpt-5.6-terra', 'commandcode/deepseek/deepseek-v4.1-flash'],
          settings_route: '#/settings',
        }}
        onOpenSettings={onOpenSettings}
      />,
    );
    expect(screen.getByText('gpt-5.6-terra')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: '查看运行时' }));
    expect(onOpenSettings).toHaveBeenCalledOnce();
  });
});
