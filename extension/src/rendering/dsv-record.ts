/** CSP-safe record conversion for Mermaid's bundled d3-dsv CSV/TSV parser. */
export function dsvObjectConverter(columns: string[]) {
  return (values: string[]) => Object.fromEntries(columns.map((name, index) => [name, values[index] || '']));
}
