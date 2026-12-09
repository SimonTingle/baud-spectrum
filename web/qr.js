/* BAUD SPECTRUM - minimal QR encoder: byte mode, ECC level L, versions 1-10.
 * QR.encode(text) -> {size, version, get(x, y)}  (get(x, y) is true for a dark module)
 * QR.draw(canvas, text)  paints the code, centred, with a 4-module quiet zone.
 * Throws RangeError when the text does not fit in version 10. UMD: globalThis.QR / module.exports. */
(function (root) {
  'use strict';

  // ECC L block layout per version: [ecPerBlock, g1Blocks, g1Data, g2Blocks, g2Data]
  var BLOCKS = [null,
    [7, 1, 19, 0, 0], [10, 1, 34, 0, 0], [15, 1, 55, 0, 0], [20, 1, 80, 0, 0],
    [26, 1, 108, 0, 0], [18, 2, 68, 0, 0], [20, 2, 78, 0, 0], [24, 2, 97, 0, 0],
    [30, 2, 116, 0, 0], [18, 2, 68, 2, 69]];
  var ALIGN = [null, [], [6, 18], [6, 22], [6, 26], [6, 30], [6, 34],
    [6, 22, 38], [6, 24, 42], [6, 26, 46], [6, 28, 50]];
  var ECL_L = 1; // format-info bits for ECC level L
  var MAX_VERSION = 10;
  var P1 = [1, 0, 1, 1, 1, 0, 1, 0, 0, 0, 0];
  var P2 = [0, 0, 0, 0, 1, 0, 1, 1, 1, 0, 1];

  function dataCodewords(v) { var b = BLOCKS[v]; return b[1] * b[2] + b[3] * b[4]; }
  function ccBits(v) { return v <= 9 ? 8 : 16; }

  // GF(256) arithmetic with primitive polynomial 0x11D.
  function gfMul(x, y) {
    var z = 0;
    for (var i = 7; i >= 0; i--) {
      z = (z << 1) ^ ((z >>> 7) * 0x11d);
      z ^= ((y >>> i) & 1) * x;
    }
    return z;
  }

  function rsDivisor(degree) {
    var result = [];
    for (var i = 0; i < degree; i++) result.push(0);
    result[degree - 1] = 1;
    var root = 1;
    for (i = 0; i < degree; i++) {
      for (var j = 0; j < degree; j++) {
        result[j] = gfMul(result[j], root);
        if (j + 1 < degree) result[j] ^= result[j + 1];
      }
      root = gfMul(root, 0x02);
    }
    return result;
  }

  function rsRemainder(data, divisor) {
    var result = [];
    for (var i = 0; i < divisor.length; i++) result.push(0);
    data.forEach(function (b) {
      var factor = b ^ result.shift();
      result.push(0);
      divisor.forEach(function (c, k) { result[k] ^= gfMul(c, factor); });
    });
    return result;
  }

  // Byte-mode bit stream, terminator, byte alignment and pad codewords.
  function encodeData(bytes, v) {
    var bits = [];
    function put(val, n) { for (var i = n - 1; i >= 0; i--) bits.push((val >>> i) & 1); }
    var cap = dataCodewords(v) * 8;
    put(0x4, 4);
    put(bytes.length, ccBits(v));
    for (var b = 0; b < bytes.length; b++) put(bytes[b], 8);
    put(0, Math.min(4, cap - bits.length));
    while (bits.length % 8) bits.push(0);
    var out = [];
    for (var i = 0; i < bits.length; i += 8) {
      var c = 0;
      for (var j = 0; j < 8; j++) c = (c << 1) | bits[i + j];
      out.push(c);
    }
    for (var p = 0; out.length < dataCodewords(v); p++) out.push(p % 2 ? 0x11 : 0xec);
    return out;
  }

  // Split into blocks, append Reed-Solomon codewords, interleave.
  function addEcc(data, v) {
    var b = BLOCKS[v], ec = b[0], div = rsDivisor(ec), blocks = [], pos = 0;
    [[b[1], b[2]], [b[3], b[4]]].forEach(function (g) {
      for (var i = 0; i < g[0]; i++) { blocks.push(data.slice(pos, pos + g[1])); pos += g[1]; }
    });
    var ecc = blocks.map(function (blk) { return rsRemainder(blk, div); });
    var maxLen = 0;
    blocks.forEach(function (blk) { if (blk.length > maxLen) maxLen = blk.length; });
    var out = [];
    for (var i = 0; i < maxLen; i++) {
      blocks.forEach(function (blk) { if (i < blk.length) out.push(blk[i]); });
    }
    for (i = 0; i < ec; i++) ecc.forEach(function (e) { out.push(e[i]); });
    return out;
  }

  // Matrix: m.size, m.dark (Uint8Array), m.fn (1 where a function pattern lives).
  function setFn(m, x, y, dark) {
    var i = y * m.size + x;
    m.dark[i] = dark ? 1 : 0;
    m.fn[i] = 1;
  }

  function drawFormat(m, mask) {
    var n = m.size, data = (ECL_L << 3) | mask, rem = data, i;
    for (i = 0; i < 10; i++) rem = (rem << 1) ^ ((rem >>> 9) * 0x537);
    var bits = ((data << 10) | rem) ^ 0x5412;
    function bit(k) { return ((bits >>> k) & 1) !== 0; }
    for (i = 0; i <= 5; i++) setFn(m, 8, i, bit(i));
    setFn(m, 8, 7, bit(6));
    setFn(m, 8, 8, bit(7));
    setFn(m, 7, 8, bit(8));
    for (i = 9; i < 15; i++) setFn(m, 14 - i, 8, bit(i));
    for (i = 0; i < 8; i++) setFn(m, n - 1 - i, 8, bit(i));
    for (i = 8; i < 15; i++) setFn(m, 8, n - 15 + i, bit(i));
    setFn(m, 8, n - 8, true);
  }

  function drawVersion(m, v) {
    var rem = v, i;
    for (i = 0; i < 12; i++) rem = (rem << 1) ^ ((rem >>> 11) * 0x1f25);
    var bits = (v << 12) | rem;
    for (i = 0; i < 18; i++) {
      var b = ((bits >>> i) & 1) !== 0;
      var a = m.size - 11 + (i % 3), c = Math.floor(i / 3);
      setFn(m, a, c, b);
      setFn(m, c, a, b);
    }
  }

  function drawFunction(m, v) {
    var n = m.size, i, j;
    for (i = 0; i < n; i++) {
      setFn(m, 6, i, i % 2 === 0);
      setFn(m, i, 6, i % 2 === 0);
    }
    [[3, 3], [n - 4, 3], [3, n - 4]].forEach(function (c) {
      for (var dy = -4; dy <= 4; dy++) {
        for (var dx = -4; dx <= 4; dx++) {
          var x = c[0] + dx, y = c[1] + dy;
          if (x >= 0 && y >= 0 && x < n && y < n) {
            var d = Math.max(Math.abs(dx), Math.abs(dy));
            setFn(m, x, y, d !== 2 && d !== 4);
          }
        }
      }
    });
    var p = ALIGN[v], last = p.length - 1;
    for (i = 0; i < p.length; i++) {
      for (j = 0; j < p.length; j++) {
        if ((i === 0 && j === 0) || (i === 0 && j === last) || (i === last && j === 0)) continue;
        for (var ay = -2; ay <= 2; ay++) {
          for (var ax = -2; ax <= 2; ax++) {
            setFn(m, p[i] + ax, p[j] + ay, Math.max(Math.abs(ax), Math.abs(ay)) !== 1);
          }
        }
      }
    }
    drawFormat(m, 0);
    if (v >= 7) drawVersion(m, v);
  }

  function placeData(m, codes) {
    var n = m.size, idx = 0, total = codes.length * 8;
    for (var right = n - 1; right >= 1; right -= 2) {
      if (right === 6) right = 5;
      for (var vert = 0; vert < n; vert++) {
        for (var j = 0; j < 2; j++) {
          var x = right - j;
          var upward = ((right + 1) & 2) === 0;
          var y = upward ? n - 1 - vert : vert;
          var p = y * n + x;
          if (!m.fn[p] && idx < total) {
            m.dark[p] = (codes[idx >>> 3] >>> (7 - (idx & 7))) & 1;
            idx++;
          }
        }
      }
    }
  }

  function maskBit(mask, x, y) {
    switch (mask) {
      case 0: return (x + y) % 2 === 0;
      case 1: return y % 2 === 0;
      case 2: return x % 3 === 0;
      case 3: return (x + y) % 3 === 0;
      case 4: return (Math.floor(x / 3) + Math.floor(y / 2)) % 2 === 0;
      case 5: return (x * y) % 2 + (x * y) % 3 === 0;
      case 6: return ((x * y) % 2 + (x * y) % 3) % 2 === 0;
      default: return ((x + y) % 2 + (x * y) % 3) % 2 === 0;
    }
  }

  function applyMask(m, mask) {
    var n = m.size;
    for (var y = 0; y < n; y++) {
      for (var x = 0; x < n; x++) {
        var p = y * n + x;
        if (!m.fn[p] && maskBit(mask, x, y)) m.dark[p] ^= 1;
      }
    }
  }

  function matchAt(a, k, pat) {
    for (var i = 0; i < pat.length; i++) if (a[k + i] !== pat[i]) return false;
    return true;
  }

  function linePenalty(a) {
    var s = 0, run = 1, k;
    for (k = 1; k <= a.length; k++) {
      if (k < a.length && a[k] === a[k - 1]) run++;
      else {
        if (run >= 5) s += 3 + (run - 5);
        run = 1;
      }
    }
    for (k = 0; k + 11 <= a.length; k++) {
      if (matchAt(a, k, P1) || matchAt(a, k, P2)) s += 40;
    }
    return s;
  }

  function penalty(m) {
    var n = m.size, d = m.dark, score = 0, i, j, lines = [];
    for (i = 0; i < n; i++) {
      var row = [], col = [];
      for (j = 0; j < n; j++) { row.push(d[i * n + j]); col.push(d[j * n + i]); }
      lines.push(row, col);
    }
    lines.forEach(function (ln) { score += linePenalty(ln); });
    for (i = 0; i < n - 1; i++) {
      for (j = 0; j < n - 1; j++) {
        var c = d[i * n + j];
        if (c === d[i * n + j + 1] && c === d[(i + 1) * n + j] && c === d[(i + 1) * n + j + 1]) score += 3;
      }
    }
    var dark = 0;
    for (i = 0; i < d.length; i++) dark += d[i];
    score += (Math.ceil(Math.abs(dark * 20 - d.length * 10) / d.length) - 1) * 10;
    return score;
  }

  function build(v, codes, mask) {
    var n = v * 4 + 17;
    var m = { size: n, dark: new Uint8Array(n * n), fn: new Uint8Array(n * n) };
    drawFunction(m, v);
    placeData(m, codes);
    applyMask(m, mask);
    drawFormat(m, mask);
    return m;
  }

  function encode(text) {
    var bytes = new TextEncoder().encode(String(text));
    var v = 0, k;
    for (k = 1; k <= MAX_VERSION; k++) {
      if (4 + ccBits(k) + bytes.length * 8 <= dataCodewords(k) * 8) { v = k; break; }
    }
    if (!v) throw new RangeError('QR: text too long');
    var codes = addEcc(encodeData(bytes, v), v);
    var best = null, bestScore = Infinity;
    for (var mask = 0; mask < 8; mask++) {
      var m = build(v, codes, mask);
      var s = penalty(m);
      if (s < bestScore) { bestScore = s; best = m; }
    }
    return {
      size: best.size,
      version: v,
      get: function (x, y) { return best.dark[y * best.size + x] === 1; }
    };
  }

  function draw(canvas, text) {
    var qr = encode(text);
    var g = canvas.getContext('2d');
    var W = canvas.width, H = canvas.height;
    var s = Math.max(1, Math.floor(Math.min(W, H) / (qr.size + 8)));
    var ox = Math.floor((W - qr.size * s) / 2), oy = Math.floor((H - qr.size * s) / 2);
    g.fillStyle = '#fff';
    g.fillRect(0, 0, W, H);
    g.fillStyle = '#000';
    for (var y = 0; y < qr.size; y++) {
      for (var x = 0; x < qr.size; x++) {
        if (qr.get(x, y)) g.fillRect(ox + x * s, oy + y * s, s, s);
      }
    }
    return qr;
  }

  var QR = { encode: encode, draw: draw };
  root.QR = QR;
  if (typeof module !== 'undefined' && module.exports) module.exports = QR;
})(typeof globalThis !== 'undefined' ? globalThis : this);
