import { defineConfig, loadEnv } from 'vite';
import react from '@vitejs/plugin-react';

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), ['HOST', 'PORT']);
  return {
    plugins: [react()],
    envPrefix: 'REACT_APP_',
    server: { host: env.HOST || 'localhost', port: Number(env.PORT) || 3000 },
    build: { outDir: 'build' },
    test: { environment: 'jsdom', globals: true, setupFiles: ['./src/setupTests.js'] },
  };
});
