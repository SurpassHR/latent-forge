import { fileURLToPath } from 'node:url';
import { defineConfig } from 'vitest/config';
import react from '@vitejs/plugin-react';

const studioUiRoot = fileURLToPath(new URL('./packages/studio-ui/src', import.meta.url));

export default defineConfig({
  plugins: [react()],
  resolve: {
    alias: [
      { find: '@xmsthc/studio-ui/styles.css', replacement: `${studioUiRoot}/styles/index.css` },
      { find: '@xmsthc/studio-ui/tokens.css', replacement: `${studioUiRoot}/styles/tokens.css` },
      { find: '@xmsthc/studio-ui', replacement: `${studioUiRoot}/index.ts` },
    ],
  },
  base: '/',
  build: {
    outDir: 'dist',
    emptyOutDir: true,
    sourcemap: true,
  },
  server: {
    proxy: {
      '/api': 'http://127.0.0.1:8000',
      '/data': 'http://127.0.0.1:8000',
      '/ws': { target: 'ws://127.0.0.1:8000', ws: true },
    },
  },
  test: {
    environment: 'jsdom',
    setupFiles: ['./src/test-setup.ts'],
    css: true,
    exclude: ['e2e/**', 'node_modules/**', 'dist/**', 'packages/**'],
  },
});
