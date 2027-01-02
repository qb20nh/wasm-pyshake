// Restore the memory from just after the start before every call.
export function resetter(instance) {
  const memory = Object.values(instance.exports).find((e) => e instanceof WebAssembly.Memory && e !== instance.exports.cov);
  const all = new Uint8Array(memory.buffer); let end = all.length; while (end && !all[end - 1]) end--;
  const saved = all.slice(0, end); let runs = 0, ms = 0;
  return { reset() { const t = performance.now(); const now = new Uint8Array(memory.buffer); now.set(saved); now.fill(0, end); ms += performance.now() - t; runs++; }, stats: () => ({ savedMB: (end / 1048576).toFixed(1), nowMB: memory.buffer.byteLength / 1048576, msPerReset: (ms / runs).toFixed(2) }) };
}
