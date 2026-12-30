// 前端开发服务器和自动化测试共用配置.
import react from "@vitejs/plugin-react";
import { loadEnv } from "vite";
import { defineConfig } from "vitest/config";

export default defineConfig(({ mode }) => {
  // 默认代理到 README 约定的 8000 端口; 本地验证时可以用 VITE_API_PROXY_TARGET 临时指向其他端口.
  const environment = loadEnv(mode, ".", "VITE_");
  const proxyTarget = environment.VITE_API_PROXY_TARGET || "http://127.0.0.1:8000";
  return {
    plugins: [react()],
    server: {
      port: 5173,
      // 开发时浏览器只访问 5173, 由 Vite 把 /api 请求代理到本地 FastAPI, 避免跨域配置.
      proxy: {
        "/api": {
          target: proxyTarget,
          changeOrigin: true,
        },
      },
    },
    test: {
      environment: "jsdom",
      setupFiles: "./src/test/setup.ts",
      css: true,
    },
  };
});
