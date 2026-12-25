import {fileURLToPath} from 'node:url'
import {defineConfig} from 'vite'

// Two pages: the CRM (index.html) and the website visitor's web chat (chat.html, plan of the channels, 2.3).
export default defineConfig({
  build: {
    rollupOptions: {
      input: {
        main: fileURLToPath(new URL('./index.html', import.meta.url)),
        chat: fileURLToPath(new URL('./chat.html', import.meta.url)),
      },
    },
  },
})
