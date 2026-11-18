import { defineConfig } from 'vitest/config';
import react from '@vitejs/plugin-react';

const backendTarget = process.env.VITE_API_PROXY_TARGET || 'http://127.0.0.1:8000';

export default defineConfig({
  base: '/app/',
  plugins: [react()],
  server: { proxy: { '/api': backendTarget, '/health': backendTarget } },
  test: { environment: 'jsdom', setupFiles: './src/test/setup.js', css: true, exclude: ['e2e/**', 'node_modules/**', 'dist/**'] },
});
