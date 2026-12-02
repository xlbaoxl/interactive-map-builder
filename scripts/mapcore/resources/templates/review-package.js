(function () {
  "use strict";
  const IMB = window.InteractiveMapBuilder;
  const MAX_PACKAGE = 256 * 1024 * 1024;
  const namePattern = /^(review\.json|audio\/[a-f0-9]{32}\.[a-z0-9]{2,5})$/;

  async function crc(blob, table) {
    const reader = blob.stream().getReader();
    let hash = 0xffffffff;
    while (true) {
      const { done, value } = await reader.read();
      if (done) { return (hash ^ 0xffffffff) >>> 0; }
      for (const byte of value) { hash = (hash >>> 8) ^ table[(hash ^ byte) & 255]; }
    }
  }

  function crcTable() {
    return Array.from({ length: 256 }, (_, byte) => {
      for (let bit = 0; bit < 8; bit++) { byte = (byte >>> 1) ^ (byte & 1 ? 0xedb88320 : 0); }
      return byte;
    });
  }

  function header(size, fields) {
    const view = new DataView(new ArrayBuffer(size));
    for (const [offset, value, length = 2] of fields) {
      if (length === 4) { view.setUint32(offset, value, true); }
      else { view.setUint16(offset, value, true); }
    }
    return view.buffer;
  }

  // Standard stored ZIP entries keep audio independently extractable without a library.
  IMB.opinionPack = async function (files) {
    const encoder = new TextEncoder();
    const table = crcTable();
    const parts = [];
    const central = [];
    let offset = 0;
    let centralSize = 0;
    for (const [name, blob] of files) {
      if (!namePattern.test(name) || offset + blob.size > MAX_PACKAGE) { throw new Error("invalid package"); }
      const key = encoder.encode(name);
      const checksum = await crc(blob, table);
      parts.push(header(30, [[0, 0x04034b50, 4], [4, 20], [12, 33], [14, checksum, 4],
        [18, blob.size, 4], [22, blob.size, 4], [26, key.length]]), key, blob);
      central.push(header(46, [[0, 0x02014b50, 4], [4, 20], [6, 20], [14, 33], [16, checksum, 4],
        [20, blob.size, 4], [24, blob.size, 4], [28, key.length], [42, offset, 4]]), key);
      offset += 30 + key.length + blob.size;
      centralSize += 46 + key.length;
    }
    return new Blob([...parts, ...central, header(22, [[0, 0x06054b50, 4], [8, files.size], [10, files.size],
      [12, centralSize, 4], [16, offset, 4]])], { type: "application/zip" });
  };

  IMB.opinionUnpack = async function (file) {
    if (file.size > MAX_PACKAGE || file.size < 22) { throw new Error("invalid package"); }
    const end = new DataView(await file.slice(-22).arrayBuffer());
    const count = end.getUint16(10, true);
    const centralStart = end.getUint32(16, true);
    if (end.getUint32(0, true) !== 0x06054b50 || count > 5001 ||
        centralStart + end.getUint32(12, true) !== file.size - 22) { throw new Error("invalid package"); }
    const decoder = new TextDecoder();
    const table = crcTable();
    const files = new Map();
    let offset = 0;
    while (offset < centralStart) {
      if (centralStart - offset < 30 || files.size >= count) { throw new Error("invalid entry"); }
      const entry = new DataView(await file.slice(offset, offset + 30).arrayBuffer());
      const size = entry.getUint32(22, true);
      const keySize = entry.getUint16(26, true);
      const dataStart = offset + 30 + keySize;
      if (entry.getUint32(0, true) !== 0x04034b50 || entry.getUint16(6, true) !== 0 ||
          entry.getUint16(8, true) !== 0 || entry.getUint16(28, true) !== 0 ||
          entry.getUint32(18, true) !== size || keySize > 64 || dataStart + size > centralStart) {
        throw new Error("invalid entry");
      }
      const key = decoder.decode(await file.slice(offset + 30, dataStart).arrayBuffer());
      const blob = file.slice(dataStart, dataStart + size);
      if (!namePattern.test(key) || files.has(key) || (key === "review.json" && size > 5 * 1024 * 1024) ||
          await crc(blob, table) !== entry.getUint32(14, true)) { throw new Error("invalid entry"); }
      files.set(key, blob);
      offset = dataStart + size;
    }
    if (files.size !== count || !files.has("review.json")) { throw new Error("missing review"); }
    return files;
  };
}());
