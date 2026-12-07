import { svelte } from '@sveltejs/vite-plugin-svelte'
import { defineConfig } from 'vite'

// Two same-origin proxies mirror serve.py so `npm run dev` behaves like the
// deployed console: `/api/*` goes to the store, `/gw/*` to the gateway admin
// plane (which serve.py reaches without the prefix via a rewrite).
const proxy = (target, strip = false) => ({
  target,
  changeOrigin: true,
  ...(strip ? { rewrite: (p) => p.replace(/^\/gw/, '') } : {}),
})

export default defineConfig({
  plugins: [svelte()],
  server: {
    proxy: {
      '/api': proxy('http://127.0.0.1:8787'),
      '/gw': proxy('http://127.0.0.1:8790', true),
    },
  },
  preview: {
    proxy: {
      '/api': proxy('http://127.0.0.1:8787'),
      '/gw': proxy('http://127.0.0.1:8790', true),
    },
  },
})
