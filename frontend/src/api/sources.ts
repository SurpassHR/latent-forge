import type { SourceDefinition } from './types';

export const SOURCE_DEFINITIONS: SourceDefinition[] = [
  { id: 'danbooru', label: 'Danbooru', defaultTags: 'example_character rating:general' },
  { id: 'bing', label: 'Bing', defaultTags: 'example character anime' },
  { id: 'google', label: 'Google', defaultTags: 'example character' },
  { id: 'x', label: 'X', defaultTags: 'example_creator' },
  { id: 'gelbooru', label: 'Gelbooru', defaultTags: 'example_character rating:general' },
  { id: 'rule34xxx', label: 'rule34.xxx', defaultTags: 'example_character' },
];
