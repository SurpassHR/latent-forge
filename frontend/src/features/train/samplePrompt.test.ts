import { describe, expect, it } from 'vitest';
import { groupSamplesByPrompt, promptForSample, samplesInPromptOrder } from './samplePrompt';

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

function sample(name: string, epoch: number, prompt?: string) {
  return { name, path: name, epoch, prompt, time: epoch };
}

describe('groupSamplesByPrompt', () => {
  it('keeps each prompt together and orders its epochs for comparison', () => {
    const groups = groupSamplesByPrompt([
      sample('run_e000002_01_2.png', 2),
      sample('run_e000001_00_1.png', 1),
      sample('run_e000003_00_3.png', 3),
      sample('run_e000003_01_3.png', 3),
    ], prompts);

    expect(groups.map((group) => group.prompt)).toEqual([
      prompts[0],
      prompts[1],
    ]);
    expect(groups[0].samples.map((item) => item.epoch)).toEqual([1, 3]);
    expect(groups[1].samples.map((item) => item.epoch)).toEqual([2, 3]);
  });

  it('puts live prompts outside the job snapshot after the configured prompts', () => {
    const groups = groupSamplesByPrompt([
      sample('run_e000002_00_2.png', 2, 'live person prompt'),
      sample('run_e000001_00_1.png', 1),
    ], prompts);

    expect(groups.map((group) => group.index)).toEqual([0, null]);
    expect(groups[1].prompt).toBe('live person prompt');
  });

  it('flattens in prompt order for lightbox navigation', () => {
    expect(samplesInPromptOrder([
      sample('run_e000002_01_2.png', 2),
      sample('run_e000001_00_1.png', 1),
    ], prompts).map((item) => item.epoch)).toEqual([1, 2]);
  });
});
