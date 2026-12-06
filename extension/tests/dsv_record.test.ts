import { describe, expect, it } from 'vitest';
import { csvParse } from 'd3-dsv';
import { dsvObjectConverter } from '../src/rendering/dsv-record';

describe('CSP-safe CSV/TSV records', () => {
  it('matches d3-dsv records for duplicate headers, blanks, quotes and Unicode', () => {
    const csv = 'title,title,α,"quote""name"\nfirst,last,,text';
    const expected = csvParse(csv);
    const convert = dsvObjectConverter(expected.columns);
    expect(convert(['first', 'last', '', 'text'])).toEqual(expected[0]);
    expect(dsvObjectConverter(['a', 'b'])(['value'])).toEqual({a: 'value', b: ''});
  });

  it('treats prototype-like headers as data without mutating prototypes', () => {
    const row = dsvObjectConverter(['__proto__', 'constructor'])(['value', 'name']);
    expect(Object.getPrototypeOf(row)).toBe(Object.prototype);
    expect(Object.hasOwn(row, '__proto__')).toBe(true);
    expect(row['__proto__']).toBe('value');
    expect(row.constructor).toBe('name');
    expect(({} as Record<string, unknown>).polluted).toBeUndefined();
  });
});
