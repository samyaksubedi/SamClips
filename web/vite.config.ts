// vite.config.ts — build/dev settings for the SamClips dashboard.
//   * react + tailwind plugins
//   * "@/..." import alias → src/ (what shadcn/ui components expect)
//   * dev server proxies /api and /media to the FastAPI backend (samclips api on :8000),
//     so `npm run dev` gets live reload while talking to the real data
import path from 'node:path'
import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: {
    alias: { '@': path.resolve(__dirname, './src') },
  },
  server: {
    port: 5173,
    proxy: {
      '/api': 'http://127.0.0.1:8000',
      '/media': 'http://127.0.0.1:8000',
    },
  },
})
