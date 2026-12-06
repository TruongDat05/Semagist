/**
 * Package the Manifest V3 Chrome Extension with esbuild.
 *
 * Build dist/background.js from background/index.ts, dist/content.js from
 * content/index.ts, and dist/sidepanel/main.js from sidepanel/main.tsx.
 * Package the content script as a self-contained bundle.
 *
 * Copy the manifest, index.html, and styles.css to their declared paths.
 * Configure the backend origin and corresponding host permissions for local
 * or public builds.
 */

import * as esbuild from 'esbuild';
import { cspSafeDsvPlugin } from './build/csp-safe-dsv.mjs';
import * as fs from 'node:fs';
import * as path from 'node:path';
import { fileURLToPath } from 'node:url';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

const storeBuild = process.argv.includes('--store');
const outDir = path.resolve(process.env.SEMAGIST_OUT_DIR || path.resolve(__dirname, 'dist'));

async function build() {
  if (!fs.existsSync(outDir)) {
    fs.mkdirSync(outDir, { recursive: true });
  }
  const sidepanelDist = path.resolve(outDir, 'sidepanel');
  if (!fs.existsSync(sidepanelDist)) {
    fs.mkdirSync(sidepanelDist, { recursive: true });
  }

  // Read and adjust manifest for unpacked distribution package in dist/
  const manifestContent = fs.readFileSync(path.resolve(__dirname, 'manifest.json'), 'utf-8');
  const manifest = JSON.parse(manifestContent);
  const backendOrigin = new URL(process.env.BACKEND_URL || 'http://localhost:8000').origin;
  if (storeBuild && backendOrigin.startsWith('http:')) {
    throw new Error('Store builds require an explicit HTTPS BACKEND_URL.');
  }
  if (storeBuild) {
    manifest.name = 'Semagist';
    delete manifest.key; // The first Web Store upload gets a new Store-assigned ID.
  }
  manifest.content_security_policy = {
    extension_pages: `script-src 'self'; object-src 'none'; base-uri 'none'; connect-src 'self' ${backendOrigin}; img-src 'self' data: blob: https:; style-src 'self' 'unsafe-inline'; font-src 'self'; frame-src 'none'`,
  };
  if (manifest.background?.service_worker) {
    manifest.background.service_worker = manifest.background.service_worker.replace(/^dist\//, '');
  }
  if (Array.isArray(manifest.content_scripts)) {
    for (const cs of manifest.content_scripts) {
      if (Array.isArray(cs.js)) {
        cs.js = cs.js.map((p) => p.replace(/^dist\//, ''));
      }
    }
  }
  if (manifest.side_panel?.default_path) {
    manifest.side_panel.default_path = manifest.side_panel.default_path.replace(/^dist\//, '');
  }
  if (Array.isArray(manifest.web_accessible_resources)) {
    for (const war of manifest.web_accessible_resources) {
      if (Array.isArray(war.resources)) {
        war.resources = war.resources.map((p) => p.replace(/^dist\//, ''));
      }
    }
  }
  const webSessionScript = manifest.content_scripts.find(cs => cs.js.includes('web-session.js'));
  webSessionScript.matches = [`${backendOrigin}/*`];
  const backendUrl = new URL(backendOrigin);
  if (backendUrl.protocol !== 'https:' && !(backendUrl.protocol === 'http:' && ['localhost', '127.0.0.1', '[::1]'].includes(backendUrl.hostname))) {
    throw new Error('BACKEND_URL must use HTTPS or a loopback development origin.');
  }
  // Grant only the selected API host; beta builds do not need local API access.
  manifest.host_permissions = [...new Set([
    ...(manifest.host_permissions || []).filter(p => p.startsWith('https://arxiv.org/')),
    `${backendOrigin}/*`,
  ])];
  fs.writeFileSync(
    path.resolve(outDir, 'manifest.json'),
    JSON.stringify(manifest, null, 2),
    'utf-8'
  );

  fs.copyFileSync(
    path.resolve(__dirname, 'src/sidepanel/index.html'),
    path.resolve(sidepanelDist, 'index.html')
  );
  fs.copyFileSync(
    path.resolve(__dirname, 'src/sidepanel/styles.css'),
    path.resolve(sidepanelDist, 'styles.css')
  );
  fs.copyFileSync(path.resolve(__dirname, 'public/privacy.html'), path.resolve(outDir, 'privacy.html'));
  fs.cpSync(path.resolve(__dirname, 'icons'), path.resolve(outDir, 'icons'), { recursive: true });

  fs.copyFileSync(path.join(__dirname, 'node_modules/katex/dist/katex.min.css'), path.join(sidepanelDist, 'katex.min.css'));
  fs.cpSync(path.join(__dirname, 'node_modules/katex/dist/fonts'), path.join(sidepanelDist, 'fonts'), { recursive: true });
  const customFontsDir = path.resolve(__dirname, 'src/sidepanel/fonts');
  if (fs.existsSync(customFontsDir)) {
    fs.cpSync(customFontsDir, path.join(sidepanelDist, 'fonts'), { recursive: true });
  }

  const buildOptions = {
    bundle: true,
    minify: true,
    sourcemap: !storeBuild,
    legalComments: 'external',
    metafile: true,
    target: ['chrome114'],
    define: {
      'process.env.NODE_ENV': JSON.stringify(process.env.NODE_ENV || 'production'),
      'process.env.BACKEND_URL': JSON.stringify(backendOrigin)
    }
  };

  const entryPoints = [
    { in: path.resolve(__dirname, 'src/background/index.ts'), out: 'background' },
    { in: path.resolve(__dirname, 'src/content/index.ts'), out: 'content' },
    { in: path.resolve(__dirname, 'src/content/web-session.ts'), out: 'web-session' },
    { in: path.resolve(__dirname, 'src/sidepanel/main.tsx'), out: 'sidepanel/main' }
  ];

  const result = await esbuild.build({
    ...buildOptions,
    plugins: [cspSafeDsvPlugin],
    entryPoints,
    outdir: outDir,
    format: 'esm'
  });

  if (!storeBuild) {
    // Keep old bookmarks working without packaging the website or checkout UI.
    const workspaceDir = path.join(outDir, 'workspace');
    fs.rmSync(workspaceDir, { recursive: true, force: true });
    fs.mkdirSync(workspaceDir, { recursive: true });
    fs.writeFileSync(path.join(workspaceDir, 'index.html'), '<!doctype html><html lang="en"><meta charset="utf-8"><title>Semagist</title><script src="redirect.js" defer></script><body>Opening Semagist website…</body></html>');
    fs.writeFileSync(path.join(workspaceDir, 'redirect.js'), `location.replace(${JSON.stringify(backendOrigin)} + '/workspace' + location.search + location.hash);\n`);
  }
  if (storeBuild) {
    // Chrome supports WOFF2. Omit the legacy WOFF/TTF fallbacks from Store builds.
    const katexCss = path.join(sidepanelDist, 'katex.min.css');
    const css = fs.readFileSync(katexCss, 'utf8').replace(/src:([^;}]+)/g, (declaration, sources) => {
      const woff2 = sources.match(/url\([^)]*\.woff2\)\s*format\([^)]*\)/);
      return woff2 ? `src:${woff2[0]}` : declaration;
    });
    fs.writeFileSync(katexCss, css);
    for (const name of fs.readdirSync(path.join(sidepanelDist, 'fonts'))) {
      if (/\.(woff|ttf)$/.test(name)) fs.unlinkSync(path.join(sidepanelDist, 'fonts', name));
    }
    writeThirdPartyNotices(result.metafile);
  }
  console.log(`Build complete -> ${outDir} (web-connected arXiv companion)`);

}


function writeThirdPartyNotices(metafile) {
  const packages = new Map();
  for (const input of Object.keys(metafile.inputs)) {
    let directory = path.dirname(path.resolve(input));
    while (directory !== path.dirname(directory)) {
      const filename = path.join(directory, 'package.json');
      if (directory.includes(`${path.sep}node_modules${path.sep}`) && fs.existsSync(filename)) {
        const pkg = JSON.parse(fs.readFileSync(filename, 'utf8'));
        if (pkg.name) {
          packages.set(directory, pkg);
          break;
        }
      }
      directory = path.dirname(directory);
    }
  }
  // KaTeX also supplies the locally bundled mathematical fonts.
  const katex = path.join(__dirname, 'node_modules/katex');
  packages.set(katex, JSON.parse(fs.readFileSync(path.join(katex, 'package.json'), 'utf8')));
  const notices = ['Semagist third-party notices. Dependencies are bundled locally.'];
  for (const [directory, pkg] of [...packages].sort((a, b) => a[1].name.localeCompare(b[1].name))) {
    notices.push(`\n=== ${pkg.name} ${pkg.version} (${JSON.stringify(pkg.license || 'See included notices')}) ===`);
    for (const name of fs.readdirSync(directory).filter(name => /^(license|licence|copying|notice)([.-]|$)/i.test(name))) {
      const filename = path.join(directory, name);
      if (fs.statSync(filename).isFile()) notices.push(fs.readFileSync(filename, 'utf8'));
    }
  }
  for (const name of fs.readdirSync(path.join(__dirname, 'licenses')).sort()) {
    notices.push(`\n=== ${name} ===\n` + fs.readFileSync(path.join(__dirname, 'licenses', name), 'utf8'));
  }
  fs.writeFileSync(path.join(outDir, 'THIRD_PARTY_NOTICES.txt'), notices.join('\n') + '\n');
}

build().catch((err) => {
  console.error('Build failed:', err);
  process.exit(1);
});
