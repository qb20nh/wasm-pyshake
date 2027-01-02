// Writes values in the format of Python's marshal module, version 2.
// The interpreter reads it without any extra code.

/**
 * A whole number becomes an ``int``, unless it is too large to be exact: use a
 * BigInt for those. Any other number becomes a ``float``.
 * @param kwargs an object with the arguments of the entry function
 */
export function encode(kwargs) {
  const chunks = [];
  const byte = (value) => chunks.push(Uint8Array.of(value));
  const number = (write, size) => {
    const view = new DataView(new ArrayBuffer(size));
    write(view);
    chunks.push(new Uint8Array(view.buffer));
  };
  const type = (letter) => byte(letter.charCodeAt(0));
  const int32 = (value) => number((view) => view.setInt32(0, value, true), 4);

  const integer = (value) => {
    if (value >= -(2n ** 31n) && value < 2n ** 31n) {
      type("i");
      int32(Number(value));
      return;
    }
    // Digits of 15 bits, and the sign in their count.
    const digits = [];
    for (let rest = value < 0n ? -value : value; rest; rest >>= 15n) digits.push(Number(rest & 32767n));
    type("l");
    int32(value < 0n ? -digits.length : digits.length);
    for (const digit of digits) number((view) => view.setInt16(0, digit, true), 2);
  };

  const text = (value) => {
    const bytes = utf8(value);
    type("u");
    int32(bytes.length);
    chunks.push(bytes);
  };

  const write = (value, path) => {
    if (value === null) type("N");
    else if (value === true) type("T");
    else if (value === false) type("F");
    else if (typeof value === "bigint") integer(value);
    else if (typeof value === "number") {
      if (Number.isSafeInteger(value) && !Object.is(value, -0)) integer(BigInt(value));
      else {
        type("g");
        number((view) => view.setFloat64(0, value, true), 8);
      }
    } else if (typeof value === "string") text(value);
    else if (value instanceof Uint8Array) {
      type("s");
      int32(value.length);
      chunks.push(value);
    } else if (Array.isArray(value)) {
      type("[");
      int32(value.length);
      Array.from(value).forEach((item, index) => write(item, `${path}[${index}]`));
    } else if (typeof value === "object" && [Object.prototype, null].includes(Object.getPrototypeOf(value))) {
      type("{");
      for (const [key, item] of Object.entries(value)) {
        text(key);
        write(item, path ? `${path}.${key}` : key);
      }
      type("0");
    } else {
      const kind = typeof value === "object" ? value.constructor.name : typeof value;
      throw new TypeError(`${path}: cannot send a value of type ${kind} to Python`);
    }
  };
  write(kwargs, "");

  const result = new Uint8Array(chunks.reduce((size, chunk) => size + chunk.length, 0));
  let position = 0;
  for (const chunk of chunks) {
    result.set(chunk, position);
    position += chunk.length;
  }
  return result;
}

/** UTF-8 that also has a form for half of a surrogate pair, like Python's. */
function utf8(text) {
  if (text.isWellFormed()) return new TextEncoder().encode(text);
  const bytes = [];
  for (const character of text) {
    const code = character.codePointAt(0);
    if (code >= 0xd800 && code < 0xe000) bytes.push(0xe0 | (code >> 12), 0x80 | ((code >> 6) & 63), 0x80 | (code & 63));
    else bytes.push(...new TextEncoder().encode(character));
  }
  return Uint8Array.from(bytes);
}

/** The text that ``utf8`` turned into bytes, or Python, with all its characters. */
export function decodeText(bytes) {
  const decoder = new TextDecoder("utf-8", { ignoreBOM: true }); // keeps U+FEFF at the start
  let text = "";
  let from = 0;
  // Only half of a surrogate pair begins with these two bytes, and a decoder would replace it.
  for (let i = bytes.indexOf(0xed); i >= 0; i = bytes.indexOf(0xed, i + 1)) {
    if (bytes[i + 1] < 0xa0) continue;
    text += decoder.decode(bytes.subarray(from, i)) + String.fromCharCode(0xd000 | ((bytes[i + 1] & 63) << 6) | (bytes[i + 2] & 63));
    from = i + 3;
  }
  return text + decoder.decode(bytes.subarray(from));
}
