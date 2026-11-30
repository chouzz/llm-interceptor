import { build, context } from 'esbuild'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const root = path.dirname(fileURLToPath(import.meta.url))
const opts = {
  entryPoints: [path.join(root, 'index.tsx')],
  bundle: true,
  format: 'esm',
  outfile: path.join(root, '..', 'plugin', 'desktop', 'plugin.js'),
  external: ['@hermes/plugin-sdk', 'react', 'react/jsx-runtime'],
  jsx: 'automatic',
  minify: false,
  sourcemap: false,
  logLevel: 'info',
  banner: { js: '// built from desktop-src/ — do not edit by hand' }
}

if (process.argv.includes('--watch')) {
  const ctx = await context(opts)
  await ctx.watch()
} else {
  await build(opts)
}
