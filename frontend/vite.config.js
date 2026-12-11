import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      "/api": "http://127.0.0.1:8000",
    },
  },
  // Automatic JSX runtime also for the Vitest transform pipeline (the react
  // plugin's babel pass only covers dev/build, not test).
  esbuild: {
    jsx: "automatic",
  },
  build: {
    rollupOptions: {
      output: {
        manualChunks(id) {
          if (!id.includes("node_modules")) return;
          if (
            id.includes("/react/") ||
            id.includes("\\react\\") ||
            id.includes("/react-dom/") ||
            id.includes("\\react-dom\\") ||
            id.includes("/react-router") ||
            id.includes("\\react-router") ||
            id.includes("/scheduler/") ||
            id.includes("\\scheduler\\")
          ) {
            return "vendor-react";
          }
          if (id.includes("/axios/") || id.includes("\\axios\\")) {
            return "vendor-http";
          }
          if (id.includes("/lucide-react/") || id.includes("\\lucide-react\\")) {
            return "vendor-icons";
          }
        },
      },
    },
  },
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: "./src/setupTests.js",
  },
})
