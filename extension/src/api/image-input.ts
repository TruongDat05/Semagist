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
  if (new TextEncoder().encode(JSON.stringify(request)).length > MAX_REQUEST_BYTES) throw new Error('The request exceeds 2.5 MiB. Remove an image or shorten the question.');
}
const SUPPORTED_IMAGE_TYPES = new Set(['image/png', 'image/jpeg', 'image/webp', 'image/gif', 'image/bmp']);

export function extractClipboardImages(data: DataTransfer | null | undefined): File[] {
  if (!data) return [];
  const direct = Array.from(data.files || []).filter((file) => file.type.startsWith('image/'));
  if (direct.length > 0) return direct;
  const fromItems: File[] = [];
  for (const item of Array.from(data.items || [])) {
    if (item.kind === 'file' && item.type.startsWith('image/')) {
      const file = item.getAsFile();
      if (file) fromItems.push(file);
    }
  }
  return fromItems;
}

export async function prepareImage(file: File): Promise<PreparedImage> {
  if (!SUPPORTED_IMAGE_TYPES.has(file.type)) throw new Error('Only PNG, JPEG and WebP research images are supported.');
  if (file.size > 10 * 1024 * 1024) throw new Error('Choose an image smaller than 10 MB.');
  const bitmap = await createImageBitmap(file);
  try {
    const canvas = document.createElement('canvas');
    const scale = Math.min(1, 1600 / Math.max(bitmap.width, bitmap.height));
    canvas.width = Math.max(1, Math.round(bitmap.width * scale));
    canvas.height = Math.max(1, Math.round(bitmap.height * scale));
    const ctx = canvas.getContext('2d');
    if (!ctx) throw new Error('Could not prepare this image.');
    ctx.fillStyle = '#fff'; ctx.fillRect(0, 0, canvas.width, canvas.height);
    ctx.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
    let dataUrl = canvas.toDataURL('image/jpeg', 0.9);
    if (dataUrl.length > 699000) dataUrl = canvas.toDataURL('image/jpeg', 0.65);
    const size = Math.floor((dataUrl.split(',')[1].length * 3) / 4);
    if (size > MAX_IMAGE_BYTES) throw new Error('This image is too detailed. Crop the relevant figure and attach it again.');
    const safeName = (file.name || 'pasted-image.png').slice(0, 200);
    return {id: crypto.randomUUID(), name: safeName, type:'image/jpeg',size,dataUrl};
  } finally { bitmap.close(); }
}
