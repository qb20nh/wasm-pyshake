// Lets the browser encode WebP images, instead of code in the build.
//
// Encoding takes time in which JavaScript must be free to go on, but C code cannot
// wait. So the first time that a program asks for a file, its call stops. When the
// file is ready the call runs again, from the same start, and gets it at once.

import { Waiting } from "./instance.js";

const join = (parts) => {
  const result = new Uint8Array(parts.reduce((sum, part) => sum + part.length, 0));
  let position = 0;
  for (const part of parts) {
    result.set(part, position);
    position += part.length;
  }
  return result;
};
/** The lowest ``size`` bytes of a number, the lowest one first. */
const number = (value, size) => Uint8Array.from({ length: size }, (_, i) => Math.floor(value / 256 ** i) % 256);
const chunk = (name, ...parts) => {
  const body = join(parts);
  return join([new TextEncoder().encode(name), number(body.length, 4), body, new Uint8Array(body.length % 2)]);
};

/** The chunks with the picture in a file with one image. */
function* pictureOf(file) {
  const view = new DataView(file.buffer, file.byteOffset, file.length);
  for (let position = 12; position < file.length; ) {
    const name = String.fromCharCode(...file.subarray(position, position + 4));
    const end = position + 8 + view.getUint32(position + 4, true);
    if (["ALPH", "VP8 ", "VP8L"].includes(name)) yield file.slice(position, end + (end % 2));
    position = end + (end % 2);
  }
}

/**
 * What to draw over the picture before to get this one: a part of it, in which all
 * that stays the same is transparent. If that cannot be, all of it.
 */
export function changes(pixels, before, width, height) {
  const [now, old] = [pixels, before].map((bytes) => new Uint32Array(bytes.buffer));
  let [left, top, right, bottom] = [width, height, 0, 0];
  for (let i = 0, y = 0; y < height; y++) {
    for (let x = 0; x < width; x++, i++) {
      if (now[i] === old[i]) continue;
      if (now[i] >>> 24 !== 255) return { x: 0, y: 0, width, height, pixels, blend: false };
      left = Math.min(left, x);
      right = Math.max(right, x + 1);
      top = Math.min(top, y);
      bottom = y + 1;
    }
  }
  // The file can only have even numbers for the place.
  left -= left % 2;
  top -= top % 2;
  const part = new Uint32Array((right - left) * (bottom - top));
  for (let i = 0, y = top; y < bottom; y++) {
    for (let x = left; x < right; x++, i++) {
      const place = y * width + x;
      if (now[place] !== old[place]) part[i] = now[place];
    }
  }
  const own = new Uint8ClampedArray(part.buffer);
  return { x: left, y: top, width: right - left, height: bottom - top, pixels: own, blend: true };
}

/** Browsers only encode single images. This makes an animation from them. */
export function animate(stills, { width, height, frames, loop, background }) {
  const size = [number(width - 1, 3), number(height - 1, 3)];
  const parts = stills.map((still, i) =>
    chunk(
      "ANMF",
      ...[frames[i].x / 2, frames[i].y / 2, frames[i].width - 1, frames[i].height - 1, frames[i].duration].map((value) => number(value, 3)),
      Uint8Array.of(frames[i].blend ? 0 : 2),
      ...pictureOf(still),
    ),
  );
  const head = chunk("VP8X", Uint8Array.of(0x12, 0, 0, 0), ...size);
  const body = join([new TextEncoder().encode("WEBP"), head, chunk("ANIM", number(background, 4), number(loop, 2)), ...parts]);
  return join([new TextEncoder().encode("RIFF"), number(body.length, 4), body]);
}

const same = (one, two) => {
  const [a, b] = [one, two].map((pixels) => new Uint32Array(pixels.buffer));
  return a.every((value, i) => value === b[i]);
};

async function encode(encoder, { width, height, frames, end, loop, background, still, quality }) {
  // A frame that is like the one before only makes that one longer.
  const shown = frames.filter((frame, i) => !i || !same(frame.pixels, frames[i - 1].pixels));
  const whole = { x: 0, y: 0, width, height, blend: false };
  let pictures = shown.map(({ pixels }) => ({ ...whole, pixels }));
  if (quality < 1) {
    // Drawings are smaller without any loss, and photos are not.
    const [[loss], [exact]] = await Promise.all([quality, 1].map((q) => encoder.encode(pictures.slice(0, 1), q)));
    if (exact.length <= loss.length) quality = 1;
  }
  // Transparent parts have hard edges, which only stay so without loss.
  if (quality === 1) {
    pictures = pictures.map((picture, i) => (i ? changes(picture.pixels, pictures[i - 1].pixels, width, height) : picture));
  }
  const stills = await encoder.encode(pictures, quality);
  // libwebp does not make an animation of one frame either.
  if (still || stills.length === 1) return stills[0];
  const timed = pictures.map((picture, i) => ({ ...picture, duration: (shown[i + 1]?.time ?? end) - shown[i].time }));
  return animate(stills, { width, height, frames: timed, loop, background });
}

/**
 * What the C code calls, for one call of the program and its repetitions.
 *
 * @param encoder has ``encode(pictures, quality)``, which gives a promise of a file
 *   for each picture. Those have a ``width``, a ``height`` and ``pixels``
 * @param supported whether it can do that here
 */
export function webpSession(encoder, supported = true) {
  // The start of the program and its call run again each on their own.
  const phases = { start: [], call: [] };
  let files, count, job, memory;
  return {
    /** The program starts, or starts again. */
    begin(getMemory, phase = "call") {
      memory = getMemory;
      files = phases[phase];
      count = 0;
    },
    imports: {
      webp_start(width, height) {
        job = { width, height, frames: [], file: files[count++] };
        return supported ? 1 : 0;
      },
      webp_frame(address, time, quality) {
        job.quality = Math.min(quality / 100, 1);
        if (job.file) return;
        const size = job.width * job.height * 4;
        job.frames.push({ time, pixels: new Uint8ClampedArray(memory(), address, size).slice() });
      },
      webp_finish(end, loop, background, still) {
        if (!job.file) {
          const settings = { ...job, end, loop, background: background >>> 0, still };
          const own = files;
          throw new Waiting(encode(encoder, settings).then((file) => own.push(file)));
        }
        return job.file.length;
      },
      webp_take(address) {
        new Uint8Array(memory()).set(job.file, address);
      },
    },
  };
}

// More at once would only need more memory.
const AT_ONCE = 8;

export const browserEncoder = {
  async supported() {
    if (typeof OffscreenCanvas === "undefined") return false;
    const canvas = new OffscreenCanvas(1, 1);
    canvas.getContext("2d");
    // Browsers without an encoder make another kind of file.
    return (await canvas.convertToBlob({ type: "image/webp" })).type === "image/webp";
  },
  async encode(pictures, quality) {
    const files = [];
    let next = 0;
    const work = async () => {
      const canvas = new OffscreenCanvas(1, 1);
      const context = canvas.getContext("2d", { willReadFrequently: true });
      while (next < pictures.length) {
        const place = next++;
        const { width, height, pixels } = pictures[place];
        Object.assign(canvas, { width, height }); // This clears it too.
        context.putImageData(new ImageData(pixels, width, height), 0, 0);
        const blob = await canvas.convertToBlob({ type: "image/webp", quality });
        files[place] = new Uint8Array(await blob.arrayBuffer());
      }
    };
    await Promise.all(Array.from({ length: AT_ONCE }, work));
    return files;
  },
};

/** What services.js gives to builds with this. */
let supported;
export const createSession = async () => webpSession(browserEncoder, await (supported ??= browserEncoder.supported()));
