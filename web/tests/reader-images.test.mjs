import assert from 'node:assert/strict';
import { test, afterEach, mock } from 'node:test';
import { MAX_REQUEST_BYTES, prepareImage, validateImageRequest } from '../../extension/src/api/image-input.ts';

const PNG_MAGIC = new Uint8Array([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a, 0x00, 0x00, 0x00, 0x0d]);

globalThis.createImageBitmap = async () => {
  throw Error('Unmocked bitmap');
};
afterEach(() => mock.restoreAll());

test('bounded scientific raster images up to 512 KiB retain original bytes and close decoded bitmap', async () => {
  const closed = mock.fn();
  mock.method(globalThis, 'createImageBitmap', async () => ({ width: 1200, height: 800, close: closed }));
  let canvasCalls = 0;
  globalThis.document = {
    createElement() {
      canvasCalls++;
      throw Error('Unexpected rasterization');
    },
  };
  globalThis.FileReader = class {
    readAsDataURL() {
      this.result = 'data:image/png;base64,iVBORw0KGgoAAAAN';
      this.onload();
    }
  };
  const payload = new Uint8Array(300 * 1024);
  payload.set(PNG_MAGIC, 0);
  const result = await prepareImage(new File([payload], 'chart.png', { type: 'image/png' }));
  assert.equal(result.type, 'image/png');
  assert.equal(result.dataUrl, 'data:image/png;base64,iVBORw0KGgoAAAAN');
  assert.equal(result.size, 300 * 1024);
  assert.equal(canvasCalls, 0);
  assert.equal(closed.mock.callCount(), 1);
  validateImageRequest({ images: [{ name: result.name, data_url: result.dataUrl }] });
});

test('mismatched image magic bytes do not passthrough and instead re-encode via canvas', async () => {
  const closed = mock.fn();
  mock.method(globalThis, 'createImageBitmap', async () => ({ width: 640, height: 480, close: closed }));
  let canvasCalls = 0;
  const canvas = {
    getContext: () => ({ fillRect() {}, drawImage() {} }),
    toDataURL: () => 'data:image/jpeg;base64,SlBFRw==',
  };
  globalThis.document = {
    createElement() {
      canvasCalls++;
      return canvas;
    },
  };
  const result = await prepareImage(new File(['NOT-A-PNG'], 'fake.png', { type: 'image/png' }));
  assert.equal(canvasCalls, 1);
  assert.equal(result.type, 'image/jpeg');
  assert.equal(closed.mock.callCount(), 1);
});

test('oversized dimensions retain the established compression and dimension bound', async () => {
  const closed = mock.fn();
  mock.method(globalThis, 'createImageBitmap', async () => ({ width: 3200, height: 1600, close: closed }));
  const canvas = {
    getContext: () => ({ fillRect() {}, drawImage() {} }),
    toDataURL: () => 'data:image/jpeg;base64,SlBFRw==',
  };
  globalThis.document = { createElement: () => canvas };
  const result = await prepareImage(new File([PNG_MAGIC], 'large.png', { type: 'image/png' }));
  assert.equal(canvas.width, 1600);
  assert.equal(canvas.height, 800);
  assert.equal(result.type, 'image/jpeg');
  assert.equal(closed.mock.callCount(), 1);
});

test('async toBlob encoding avoids redundant canvas redraws across quality attempts at same dimensions', async () => {
  const closed = mock.fn();
  mock.method(globalThis, 'createImageBitmap', async () => ({ width: 3200, height: 1600, close: closed }));
  let drawCalls = 0;
  let blobCalls = 0;
  const canvas = {
    getContext: () => ({
      fillRect() {},
      drawImage() { drawCalls++; },
    }),
    toBlob(cb) {
      blobCalls++;
      // First attempt exceeds budget, second fits.
      const size = blobCalls === 1 ? 600 * 1024 : 80 * 1024;
      cb(new Blob([new Uint8Array(size)], { type: 'image/jpeg' }));
    },
  };
  globalThis.document = { createElement: () => canvas };
  globalThis.FileReader = class {
    readAsDataURL() {
      this.result = 'data:image/jpeg;base64,SlBFRw==';
      this.onload();
    }
  };
  const result = await prepareImage(new File([PNG_MAGIC], 'dense-chart.png', { type: 'image/png' }));
  assert.equal(blobCalls, 2);
  assert.equal(drawCalls, 1);
  assert.equal(result.type, 'image/jpeg');
  assert.equal(result.size, 80 * 1024);
  assert.equal(closed.mock.callCount(), 1);
});

test('decode succeeds but file read failure still closes bitmap', async () => {
  const closed = mock.fn();
  mock.method(globalThis, 'createImageBitmap', async () => ({ width: 10, height: 10, close: closed }));
  globalThis.FileReader = class {
    readAsDataURL() {
      this.onerror();
    }
  };
  await assert.rejects(
    () => prepareImage(new File([PNG_MAGIC], 'chart.png', { type: 'image/png' })),
    /Could not read/,
  );
  assert.equal(closed.mock.callCount(), 1);
});

test('validateImageRequest enforces exact 2.5 MiB request limit including Unicode text', () => {
  const smallImg = 'data:image/png;base64,' + 'A'.repeat(100);
  // Multi-byte UTF-8 text ("ế" is 3 bytes in UTF-8) should be counted accurately.
  const hugeUnicodeQuestion = 'ế'.repeat(Math.ceil(MAX_REQUEST_BYTES / 3));
  assert.throws(
    () => validateImageRequest({ question: hugeUnicodeQuestion, images: [{ name: 'a.png', data_url: smallImg }] }),
    /2\.5 MiB/,
  );
});
