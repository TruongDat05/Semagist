import * as fs from 'node:fs';
import * as path from 'node:path';
import { fileURLToPath } from 'node:url';

const converterPath = fileURLToPath(new URL('../src/rendering/dsv-record.ts', import.meta.url));

// Keep the locally bundled renderer compatible with the extension's strict CSP.
export const cspSafeDsvPlugin = {
  name: 'csp-safe-renderer-dependencies',
  setup(build) {
    build.onLoad({ filter: /[\\/]node_modules[\\/].*\.[cm]?js$/ }, args => {
      const original = fs.readFileSync(args.path, 'utf8');
      let source = original;
      if (/[\\/]d3-dsv[\\/]dist[\\/]d3-dsv\.mjs$/.test(args.path)) {
        const converter = /function objectConverter\(columns\) \{[\s\S]*?\n\}/;
        if (!converter.test(source) || !source.match(converter)[0].includes('new Function')) {
          throw new Error('d3-dsv converter changed; review its CSP-safe adaptation before release.');
        }
        source = `import { dsvObjectConverter as semagistObjectConverter } from ${JSON.stringify(converterPath)};\n` +
          source.replace(converter, 'const objectConverter = semagistObjectConverter;');
      }
      // Lodash code embedded in renderer dependencies has this legacy fallback.
      // globalThis is available in every supported Chrome version and needs no eval.
      source = source.replace(/\bFunction\s*\(\s*(['"])return this\1\s*\)\s*\(\s*\)/g, 'globalThis');
      if (source === original) return;
      return { contents: source, loader: 'js', resolveDir: path.dirname(args.path) };
    });
  },
};
