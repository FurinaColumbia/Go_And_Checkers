import { build, transform } from 'esbuild'
import { createHash } from 'node:crypto'
import { readFile, writeFile } from 'node:fs/promises'
import { fileURLToPath } from 'node:url'

process.chdir(fileURLToPath(new URL('../', import.meta.url)))
async function buildGame() {
  const [app, template, css] = await Promise.all([
    build({
      entryPoints: ['web/app.js'], bundle: true, write: false, format: 'iife',
      minify: true, target: 'es2022', charset: 'utf8', legalComments: 'none'
    }),
    readFile('web/shell.html', 'utf8'),
    Promise.all(['web/style.css','web/analysis.css'].map(name=>readFile(name,'utf8')))
      .then(styles => transform(styles.join('\n'), { loader: 'css', minify: true }))
  ])
  const html = template
    .replace('/* APP_STYLE */', () => css.code)
    .replace('/* APP_SCRIPT */', () => app.outputFiles[0].text.replaceAll('</script', '<\\/script'))
  await writeFile('吃棋.html', html)
  console.log('已生成 吃棋.html · ' + Math.round(Buffer.byteLength(html) / 1024) + ' KiB')
}
if (!process.argv.includes('--rules-only')) await buildGame()
// Save the same rules for self-contained league reports on machines with just Node.
const rules = await build({
  entryPoints: ['engine/index.js'], bundle: true, write: false, format: 'iife',
  globalName: 'Rules', platform: 'browser', minify: true, legalComments: 'none', metafile: true
})
const files = {}
for (const name of Object.keys(rules.metafile.inputs).sort()) {
  const text = (await readFile(name, 'utf8')).replaceAll('\r\n', '\n')
  files[name] = createHash('sha256').update(text).digest('hex')
}
await writeFile('ai/m6/replay.json', JSON.stringify({files, script: rules.outputFiles[0].text})+'\n')
