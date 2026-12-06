import fs from 'node:fs/promises';

// d3-dsv compiles column names with new Function. Extension CSP forbids that.
export const cspSafeDsvPlugin = {
  name: 'csp-safe-dsv',
  setup(build) {
    build.onLoad({ filter: /[/\\]d3-dsv[/\\]dist[/\\]d3-dsv\.mjs$/ }, async ({ path }) => {
      const source = await fs.readFile(path, 'utf8');
      const original = /function objectConverter\(columns\) \{\s*return new Function\("d", "return \{" \+ columns\.map\(function\(name, i\) \{\s*return JSON\.stringify\(name\) \+ ": d\[" \+ i \+ "\] \|\| \\\"\\\"";\s*\}\)\.join\(","\) \+ "\}"\);\s*\}/;
      if (!original.test(source)) throw new Error('Unexpected d3-dsv source; refusing a CSP-unsafe extension build');
      return {
        contents: source.replace(original, 'function objectConverter(columns) { return function(d) { const row = {}; columns.forEach((name, i) => { row[name] = d[i] || ""; }); return row; }; }'),
        loader: 'js',
      };
    });
  },
};
