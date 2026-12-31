import { readFileSync, writeFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import * as esbuild from 'esbuild';

const here = dirname(fileURLToPath(import.meta.url));
const entry = resolve(here, 'src/app.ts');
const templatePath = resolve(here, 'src/template.html');
const outHtmlPath = resolve(here, '../server/hub.html');

const result = await esbuild.build({
  entryPoints: [entry],
  bundle: true,
  minify: true,
  format: 'iife',
  target: ['es2022'],
  write: false,
});

const jsCode = result.outputFiles[0].text.replace(/<\/script>/gi, '<\\/script>');
const template = readFileSync(templatePath, 'utf8');
if (!template.includes('<!-- INLINE_SCRIPT -->')) {
  throw new Error('Missing <!-- INLINE_SCRIPT --> marker in template.html');
}

const finalHtml = template.replace('<!-- INLINE_SCRIPT -->', () => `<script>\n${jsCode}\n</script>`);
writeFileSync(outHtmlPath, finalHtml, 'utf8');
console.log(`Built ${outHtmlPath} (${Buffer.byteLength(finalHtml, 'utf8')} bytes)`);
