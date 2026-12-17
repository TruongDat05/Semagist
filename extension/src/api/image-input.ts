/** Shared web/extension attachment limits. The server validates decoded bytes too. */
export const MAX_IMAGE_BYTES = 512 * 1024;
export const MAX_IMAGES_BYTES = 1600 * 1024;
export const MAX_IMAGES = 5;
export const MAX_REQUEST_BYTES = 2_621_440;
export interface PreparedImage { id: string; name: string; type: string; size: number; dataUrl: string }
export interface ImageInput { name: string; data_url: string }
export function validateImageRequest(request: {images?: ImageInput[]}): void {
  const images = request.images || [];
  if (images.length > MAX_IMAGES) throw new Error('Attach at most 5 images.');
  let total = 0;
  for (const image of images) {
    const encoded = image.data_url.split(',')[1] || '';
    const size = Math.floor(encoded.length * 3 / 4) - (encoded.endsWith('==') ? 2 : encoded.endsWith('=') ? 1 : 0);
    if (size > MAX_IMAGE_BYTES) throw new Error('Each prepared image must be at most 512 KiB.');
    total += size;
  }
  if (total > MAX_IMAGES_BYTES) throw new Error('Images together must be at most 1600 KiB. Crop the relevant areas.');
  let requestBytes: number;
  if (images.length === 0) {
    requestBytes = new TextEncoder().encode(JSON.stringify(request)).length;
  } else {
    const rest = { ...request, images: images.map((image) => ({ ...image, data_url: '' })) };
    requestBytes = new TextEncoder().encode(JSON.stringify(rest)).length;
    for (const image of images) {
      const url = image.data_url || '';
      requestBytes += /[^\x20-\x7e]|["\\]/.test(url)
        ? new TextEncoder().encode(JSON.stringify(url)).length - 2
        : url.length;
    }
  }
  if (requestBytes > MAX_REQUEST_BYTES) throw new Error('The request exceeds 2.5 MiB. Remove an image or shorten the question.');
}
const SUPPORTED_IMAGE_TYPES = new Set([
  'image/png',
  'image/jpeg',
  'image/webp',
  'image/gif',
  'image/bmp',
  'image/svg+xml',
]);

const EXT_TO_MIME: Record<string, string> = {
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.jpeg': 'image/jpeg',
  '.webp': 'image/webp',
  '.gif': 'image/gif',
  '.bmp': 'image/bmp',
  '.svg': 'image/svg+xml',
};

function inferImageMime(file: File): string {
  const raw = (file.type || '').trim().toLowerCase();
  if (raw) return raw;
  const name = (file.name || '').trim().toLowerCase();
  const dot = name.lastIndexOf('.');
  return dot >= 0 ? (EXT_TO_MIME[name.slice(dot)] || '') : '';
}

function sanitizeLocalSvgForCanvas(svgText: string): string {
  if (typeof DOMParser === 'undefined' || typeof XMLSerializer === 'undefined') {
    return svgText.replace(/<foreignObject[\s\S]*?<\/foreignObject>/gi, '');
  }
  const doc = new DOMParser().parseFromString(svgText, 'image/svg+xml');
  const svg = doc.documentElement;
  if (!svg || svg.nodeName.toLowerCase() !== 'svg') return svgText;
  svg.setAttribute('xmlns', 'http://www.w3.org/2000/svg');
  for (const el of Array.from(svg.querySelectorAll('script, foreignObject, foreignobject'))) {
    el.remove();
  }
  for (const imgEl of Array.from(svg.querySelectorAll('image'))) {
    const href = imgEl.getAttribute('href') || imgEl.getAttribute('xlink:href') || '';
    if (/^https?:\/\//i.test(href.trim())) {
      imgEl.remove();
    }
  }
  return new XMLSerializer().serializeToString(svg);
}

function loadImageSourceFromBlob(blob: Blob): Promise<HTMLImageElement> {
  return new Promise((resolve, reject) => {
    const url = URL.createObjectURL(blob);
    const img = new Image();
    img.onload = () => {
      URL.revokeObjectURL(url);
      resolve(img);
    };
    img.onerror = () => {
      URL.revokeObjectURL(url);
      reject(new Error('Could not decode this image.'));
    };
    img.src = url;
  });
}

function decodedByteSize(dataUrl: string): number {
  const encoded = dataUrl.split(',')[1] || '';
  const padding = encoded.endsWith('==') ? 2 : encoded.endsWith('=') ? 1 : 0;
  return Math.floor((encoded.length * 3) / 4) - padding;
}

function matchesImageSignature(bytes: Uint8Array, mime: string): boolean {
  if (mime === 'image/png') {
    return bytes.length >= 8
      && bytes[0] === 0x89 && bytes[1] === 0x50 && bytes[2] === 0x4E && bytes[3] === 0x47
      && bytes[4] === 0x0D && bytes[5] === 0x0A && bytes[6] === 0x1A && bytes[7] === 0x0A;
  }
  if (mime === 'image/jpeg') {
    return bytes.length >= 3 && bytes[0] === 0xFF && bytes[1] === 0xD8 && bytes[2] === 0xFF;
  }
  if (mime === 'image/webp') {
    return bytes.length >= 12
      && bytes[0] === 0x52 && bytes[1] === 0x49 && bytes[2] === 0x46 && bytes[3] === 0x46
      && bytes[8] === 0x57 && bytes[9] === 0x45 && bytes[10] === 0x42 && bytes[11] === 0x50;
  }
  return false;
}

function blobToDataUrl(blob: Blob): Promise<string> {
  return new Promise<string>((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result));
    reader.onerror = () => reject(new Error('Could not read this image.'));
    reader.readAsDataURL(blob);
  });
}

function canvasToBlob(canvas: HTMLCanvasElement, mime: string, quality: number): Promise<Blob | null> {
  return new Promise((resolve) => {
    canvas.toBlob((blob) => resolve(blob), mime, quality);
  });
}

export function extractClipboardImages(data: DataTransfer | null | undefined): File[] {
  if (!data) return [];
  const direct = Array.from(data.files || []).filter((file) => {
    const mime = inferImageMime(file);
    return mime.startsWith('image/');
  });
  if (direct.length > 0) return direct;
  const fromItems: File[] = [];
  for (const item of Array.from(data.items || [])) {
    if (item.kind === 'file' && (!item.type || item.type.startsWith('image/'))) {
      const file = item.getAsFile();
      if (file && inferImageMime(file).startsWith('image/')) fromItems.push(file);
    }
  }
  return fromItems;
}

export async function prepareImage(file: File, options?: { maxBytes?: number }): Promise<PreparedImage> {
  const mime = inferImageMime(file);
  if (!SUPPORTED_IMAGE_TYPES.has(mime)) {
    throw new Error('Only PNG, JPEG, WebP, GIF, BMP, and SVG research images are supported.');
  }
  if (file.size > 10 * 1024 * 1024) throw new Error('Choose an image smaller than 10 MB.');
  const targetBytes = Math.max(64 * 1024, Math.min(MAX_IMAGE_BYTES, options?.maxBytes ?? MAX_IMAGE_BYTES));

  let drawSource: CanvasImageSource;
  let natW: number;
  let natH: number;
  let bitmapToClose: ImageBitmap | null = null;

  if (mime === 'image/svg+xml') {
    const cleanSvg = sanitizeLocalSvgForCanvas(await file.text());
    const img = await loadImageSourceFromBlob(new Blob([cleanSvg], { type: 'image/svg+xml;charset=utf-8' }));
    drawSource = img;
    natW = Math.max(1, img.naturalWidth || img.width || 800);
    natH = Math.max(1, img.naturalHeight || img.height || 600);
  } else {
    try {
      const bitmap = await createImageBitmap(file);
      bitmapToClose = bitmap;
      drawSource = bitmap;
      natW = Math.max(1, bitmap.width);
      natH = Math.max(1, bitmap.height);
    } catch {
      const img = await loadImageSourceFromBlob(file);
      drawSource = img;
      natW = Math.max(1, img.naturalWidth || img.width || 800);
      natH = Math.max(1, img.naturalHeight || img.height || 600);
    }
  }

  try {
    const safeName = (file.name || 'pasted-image.png').slice(0, 200);
    // Keep already bounded raster images byte-for-byte when their file header
    // matches the declared type: charts retain crisp text and we skip re-encoding.
    if (file.size > 0 && file.size <= targetBytes && Math.max(natW, natH) <= 1600
        && ['image/png', 'image/jpeg', 'image/webp'].includes(mime)) {
      const header = new Uint8Array(await file.slice(0, 12).arrayBuffer());
      if (matchesImageSignature(header, mime)) {
        const dataUrl = await blobToDataUrl(new Blob([file], { type: mime }));
        return { id: crypto.randomUUID(), name: safeName, type: mime, size: file.size, dataUrl };
      }
    }

    const baseScale = Math.min(1, 1600 / Math.max(natW, natH));
    const attempts: Array<[number, number]> = [
      [1, 0.9],
      [1, 0.72],
      [1, 0.55],
      [0.75, 0.72],
      [0.75, 0.55],
      [0.55, 0.55],
    ];

    const useOffscreen = typeof OffscreenCanvas !== 'undefined';
    let offscreen: OffscreenCanvas | null = null;
    let offCtx: OffscreenCanvasRenderingContext2D | null = null;
    if (useOffscreen) {
      const candidate = new OffscreenCanvas(1, 1);
      if (typeof candidate.convertToBlob === 'function') {
        const candidateCtx = candidate.getContext('2d');
        if (candidateCtx) {
          offscreen = candidate;
          offCtx = candidateCtx;
        }
      }
    }

    const canvas = offscreen ? null : document.createElement('canvas');
    const ctx = offCtx ?? canvas?.getContext('2d') ?? null;
    if (!ctx) throw new Error('Could not prepare this image.');

    let drawnW = 0;
    let drawnH = 0;
    for (const [scaleFactor, quality] of attempts) {
      const width = Math.max(1, Math.round(natW * baseScale * scaleFactor));
      const height = Math.max(1, Math.round(natH * baseScale * scaleFactor));
      if (width !== drawnW || height !== drawnH) {
        if (offscreen) {
          offscreen.width = width;
          offscreen.height = height;
        } else if (canvas) {
          canvas.width = width;
          canvas.height = height;
        }
        ctx.fillStyle = '#fff';
        ctx.fillRect(0, 0, width, height);
        ctx.drawImage(drawSource, 0, 0, width, height);
        drawnW = width;
        drawnH = height;
      }

      if (offscreen) {
        const blob = await offscreen.convertToBlob({ type: 'image/jpeg', quality });
        if (blob.size > 0 && blob.size <= targetBytes) {
          const dataUrl = await blobToDataUrl(blob);
          return { id: crypto.randomUUID(), name: safeName, type: 'image/jpeg', size: blob.size, dataUrl };
        }
      } else if (canvas && typeof canvas.toBlob === 'function') {
        const blob = await canvasToBlob(canvas, 'image/jpeg', quality);
        if (blob && blob.size > 0 && blob.size <= targetBytes) {
          const dataUrl = await blobToDataUrl(blob);
          return { id: crypto.randomUUID(), name: safeName, type: 'image/jpeg', size: blob.size, dataUrl };
        }
      } else if (canvas) {
        const dataUrl = canvas.toDataURL('image/jpeg', quality);
        const size = decodedByteSize(dataUrl);
        if (size > 0 && size <= targetBytes) {
          return { id: crypto.randomUUID(), name: safeName, type: 'image/jpeg', size, dataUrl };
        }
      }
    }
    throw new Error('This image is too detailed. Crop the relevant figure and attach it again.');
  } finally {
    bitmapToClose?.close();
  }
}
