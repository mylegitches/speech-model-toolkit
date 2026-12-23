/* File names and .zip files for the Create tab's clips. */
(function () {
  const NAME_LENGTH = 20;

  /** Safe as a file or folder name on Windows, macOS and Linux. */
  function safeName(text, max = 60) {
    const clean = [...text.replace(/<[^>]*>/g, ' ').replace(/[\\/:*?"<>|\p{C}]/gu, ' ').replace(/\s+/g, ' ').trim()]
      .slice(0, max).join('').replace(/[. ]+$/, '').replace(/^[. ]+/, '');
    return /^(con|prn|aux|nul|com\d|lpt\d)$/i.test(clean) ? `${clean}_` : clean;
  }

  /** The first 20 characters of what's said (or less). */
  function clipName(text) {
    return safeName(text, NAME_LENGTH) || 'clip';
  }

  /** `name`, or `name 2`, `name 3`… when it's taken; `used` is a Set that remembers. */
  function unique(name, used) {
    let result = name;
    for (let n = 2; used.has(result.toLowerCase()); n += 1) result = `${name} ${n}`;
    used.add(result.toLowerCase());
    return result;
  }

  const CRC = Array.from({ length: 256 }, (_, n) => {
    let c = n;
    for (let k = 0; k < 8; k += 1) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
    return c >>> 0;
  });

  function crc32(bytes) {
    let c = 0xffffffff;
    for (let i = 0; i < bytes.length; i += 1) c = CRC[(c ^ bytes[i]) & 0xff] ^ (c >>> 8);
    return (c ^ 0xffffffff) >>> 0;
  }

  /** A .zip Blob of [{path, blob}] (stored, not compressed: speech WAVs barely shrink). */
  async function zip(files, now = new Date()) {
    const time = (now.getHours() << 11) | (now.getMinutes() << 5) | (now.getSeconds() >> 1);
    const date = ((now.getFullYear() - 1980) << 9) | ((now.getMonth() + 1) << 5) | now.getDate();
    const parts = [];
    const directory = [];
    let offset = 0;
    for (const file of files) {
      const name = new TextEncoder().encode(file.path);
      const data = new Uint8Array(await file.blob.arrayBuffer());
      // Shared by the local and the central header: version, UTF-8 names, stored, time, sizes
      const common = new DataView(new ArrayBuffer(26));
      [20, 0x0800, 0, time, date].forEach((v, i) => common.setUint16(i * 2, v, true));
      [crc32(data), data.length, data.length].forEach((v, i) => common.setUint32(10 + i * 4, v, true));
      common.setUint16(22, name.length, true);
      const local = new Uint8Array([0x50, 0x4b, 3, 4]);
      parts.push(local, common.buffer, name, file.blob);

      const tail = new DataView(new ArrayBuffer(14));  // comment, disk, attributes, offset
      tail.setUint32(10, offset, true);
      directory.push(new Uint8Array([0x50, 0x4b, 1, 2, 20, 0]), common.buffer, tail.buffer, name);
      offset += 30 + name.length + data.length;
    }
    const size = directory.reduce((sum, part) => sum + part.byteLength, 0);
    const end = new DataView(new ArrayBuffer(22));
    end.setUint32(0, 0x06054b50, true);
    end.setUint16(8, files.length, true);
    end.setUint16(10, files.length, true);
    end.setUint32(12, size, true);
    end.setUint32(16, offset, true);
    return new Blob([...parts, ...directory, end.buffer], { type: 'application/zip' });
  }

  globalThis.ClipFiles = { safeName, clipName, unique, zip };
})();
