import { build, transform } from 'esbuild'
import { readFile, writeFile } from 'node:fs/promises'
import { fileURLToPath } from 'node:url'

process.chdir(fileURLToPath(new URL('../', import.meta.url)))
const [app, template, css] = await Promise.all([
  build({
    entryPoints: ['web/app.js'], bundle: true, write: false, format: 'iife',
    minify: true, target: 'es2022', charset: 'utf8', legalComments: 'none'
  }),
  readFile('web/shell.html', 'utf8'),
  readFile('web/style.css', 'utf8').then(source => transform(source, { loader: 'css', minify: true }))
])
const html = template
  .replace('/* APP_STYLE */', () => css.code)
  .replace('/* APP_SCRIPT */', () => app.outputFiles[0].text.replaceAll('</script', '<\\/script'))
await writeFile('吃棋.html', html)
console.log('已生成 吃棋.html · ' + Math.round(Buffer.byteLength(html) / 1024) + ' KiB')
