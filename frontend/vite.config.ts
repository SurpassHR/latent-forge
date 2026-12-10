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
    rollupOptions: {
      output: {
        manualChunks(id) {
          const path = id.replace(/\\/g, '/');
          if (path.includes('/packages/studio-ui/')) return 'vendor-studio-ui';
          if (!path.includes('/node_modules/')) return undefined;
          if (/\/node_modules\/(react|react-dom|scheduler)\//.test(path)) return 'vendor-react';
          if (/\/node_modules\/(react-router|react-router-dom|@remix-run\/router)\//.test(path)) {
            return 'vendor-router';
          }
          if (path.includes('/node_modules/@tanstack/')) return 'vendor-query';
          return undefined;
        },
      },
    },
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
