import { defineConfig, type Plugin } from 'vite'
import react from '@vitejs/plugin-react'
import path from 'path'

const backendTarget = process.env.VITE_BACKEND_TARGET ?? 'http://localhost:8000'

const FIRST_LOAD_LIMIT_KB = 400

/** HMS-R041: the build fails when the scripts needed before anyone signs in grow past the limit. */
function firstLoadLimit(): Plugin {
  return {
    name: 'first-load-limit',
    apply: 'build',
    generateBundle(_, bundle) {
      const chunks = Object.values(bundle).filter(item => item.type === 'chunk')
      const needed = new Set(chunks.filter(chunk => chunk.isEntry || Object.keys(chunk.modules).some(id => id.endsWith('/src/App.tsx'))).map(chunk => chunk.fileName))
      for (const name of needed) for (const used of chunks.find(chunk => chunk.fileName === name)?.imports ?? []) needed.add(used)
      const kb = Math.round(chunks.filter(chunk => needed.has(chunk.fileName)).reduce((sum, chunk) => sum + Buffer.byteLength(chunk.code), 0) / 1000)
      if (kb > FIRST_LOAD_LIMIT_KB) this.error(`The first load needs ${kb} kB of scripts; the limit is ${FIRST_LOAD_LIMIT_KB} kB. Load screens with lazyPage().`)
      this.info(`First load: ${kb} kB of scripts (limit ${FIRST_LOAD_LIMIT_KB})`)
    },
  }
}

export default defineConfig({
  plugins: [react(), firstLoadLimit()],
  resolve: {
    alias: {
      '@': path.resolve(__dirname, './src'),
    },
  },
  server: {
    port: 5173,
    proxy: {
      '/api': {
        target: backendTarget,
        changeOrigin: true,
      },
      '/ws': {
        target: backendTarget.replace(/^http/, 'ws'),
        ws: true,
      },
    },
  },
})
