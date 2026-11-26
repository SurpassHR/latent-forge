import { describe, expect, it } from 'vitest';
import { promptForSample } from './samplePrompt';

const prompts = [
  'aq_cry, blue-haired girl',
  'aq_cry, pink-haired girl',
  'aq_cry, dark-haired girl',
  'aq_cry, elf girl',
];

describe('promptForSample', () => {
  it('uses the prompt index encoded in the Fizgig filename', () => {
    expect(promptForSample('aqua_crying_meme_e000003_02_20261125_1236.png', prompts))
      .toBe('aq_cry, dark-haired girl');
  });

  it('prefers a prompt supplied by the server', () => {
    expect(promptForSample('x_e000001_00_1.png', prompts, 'aq_cry, exact prompt'))
      .toBe('aq_cry, exact prompt');
  });

  it('shows a dash instead of the whole prompt list when no index matches', () => {
    expect(promptForSample('sample.png', prompts)).toBe('—');
    expect(promptForSample('x_e000001_09_1.png', prompts)).toBe('—');
  });
});
