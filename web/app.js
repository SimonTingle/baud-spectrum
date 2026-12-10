/* BAUD SPECTRUM - DOM glue. Depends on BS (core.js) and QR (qr.js).
 * Received data only reaches the page through textContent, setAttribute, or a validated
 * http(s) href. Nothing here uses innerHTML. */
(function () {
  'use strict';

  var TYPES = ['url', 'text', 'wifi', 'vcard'];
  var TYPE_LABEL = { url: 'URL', text: 'TEXT', wifi: 'WIFI', vcard: 'VCARD' };
  var VISUALS = ['bars', 'scope', 'stripes', 'all'];
  var ENCODE_LIMIT = { url: 256, text: 1024, wifi: 1024, vcard: 1024 };
  var PLACEHOLDER = {
    url: 'https://example.com/',
    text: 'HELLO FROM THE SPECTRUM',
    wifi: 'WIFI:T:WPA;S:MYNET;P:secret;;',
    vcard: 'BEGIN:VCARD\nVERSION:3.0\nFN:ADA LOVELACE\nORG:ANALYTICAL ENGINE\nEND:VCARD'
  };
  var VCARD_KEYS = ['FN', 'TEL', 'EMAIL', 'ORG', 'URL', 'NOTE'];
  var ENC_SR = 44100;
  var ACOUSTIC = ['acoustic_fast', 'acoustic_balanced', 'acoustic_robust', 'acoustic_ultra_fast', 'acoustic_ultra_robust'];
  var ACOUSTIC_DEFAULT = 'acoustic_balanced';
  var REC_SECONDS = 20;
  var LOG_MAX = 100;
  var BAND_TOP_HZ = 22000;
  var KEY = { log: 'bs_log', visual: 'bs_visual', trusted: 'bs_trusted', budget: 'baud.budget' };
  var BUDGETS = [30, 60, 120], BUDGET_DEFAULT = 60;
  var COLOR = { bars: '#ffff00', scope: '#00ffff', marker: '#ff00ff' };
  var WORKLET_SRC = "registerProcessor('bs-capture', class extends AudioWorkletProcessor {" +
    " process(inputs) { var ch = inputs[0] && inputs[0][0];" +
    " if (ch && ch.length) this.port.postMessage(ch.slice(0)); return true; } });";

  function $(id) { return document.getElementById(id); }

  function el(tag, attrs, text) {
    var node = document.createElement(tag);
    if (attrs) for (var k in attrs) node.setAttribute(k, attrs[k]);
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function load(key, fallback) {
    try {
      var v = JSON.parse(localStorage.getItem(key));
      return v === null ? fallback : v;
    } catch (e) { return fallback; }
  }

  function save(key, value) {
    try { localStorage.setItem(key, JSON.stringify(value)); } catch (e) { /* storage full or blocked */ }
  }

  function safeUrl(s) {
    try {
      var u = new URL(s);
      // No userinfo (https://trusted.com@evil.com spoofing).
      return ((u.protocol === 'https:' || u.protocol === 'http:') && !u.username && !u.password) ? u : null;
    } catch (e) { return null; }
  }

  function utf8Len(s) { return new TextEncoder().encode(s).length; }

  function audioCtxClass() { return window.AudioContext || window.webkitAudioContext; }

  var ui = {
    boot: $('boot'),
    listen: $('listen-btn'),
    visual: $('visual-select'),
    modeLabel: $('mode-label'),
    meter: $('level-meter'),
    status: $('status'),
    rec: $('rec-btn'),
    recStatus: $('rec-status'),
    diag: $('diag'),
    bars: $('bars'),
    scope: $('scope'),
    stripes: $('stripes'),
    drop: $('drop'),
    file: $('wav-file'),
    copy: $('copy-log'),
    clear: $('clear-log'),
    log: $('log'),
    logEmpty: document.querySelector('#log .log-empty'),
    tabs: Array.prototype.slice.call(document.querySelectorAll('.tab')),
    encForm: $('enc-form'),
    encType: $('enc-type'),
    encText: $('enc-text'),
    encMode: $('enc-mode'),
    encRepeats: $('enc-repeats'),
    encEstimate: $('enc-estimate'),
    budget: $('budget-select'),
    progress: $('progress'),
    encCount: $('enc-count'),
    encPlay: $('enc-play'),
    encWav: $('enc-wav'),
    qr: $('qr'),
    qrWrap: document.querySelector('.qr-wrap')
  };
  ui.stripeBars = Array.prototype.slice.call(ui.stripes.children);

  function setStatus(text) { ui.status.textContent = text; }

  // ---------- Boot ----------

  function runBoot() {
    var finished = false;
    function finish() {
      if (finished) return;
      finished = true;
      document.body.dataset.boot = 'off';
    }
    ui.boot.addEventListener('click', finish);
    setTimeout(finish, 2400);
  }

  // ---------- Tabs and visual menu ----------

  function selectTab(name) {
    document.body.dataset.tab = name;
    ui.tabs.forEach(function (t) { t.setAttribute('aria-selected', String(t.dataset.tab === name)); });
    // The encode panel ships with [hidden]; [hidden] beats the body[data-tab] CSS, so toggle it here.
    $('panel-listen').hidden = name !== 'listen';
    $('panel-encode').hidden = name !== 'encode';
    $('panel-settings').hidden = name !== 'settings';
  }

  function setVisual(v) {
    if (VISUALS.indexOf(v) < 0) v = 'bars';
    document.body.dataset.visual = v;
    ui.visual.value = v;
    // style.css hides the stripes under "all"; an inline value wins, so ALL shows every visual.
    ui.stripes.style.display = v === 'all' ? 'flex' : '';
    save(KEY.visual, v);
    if (!audio) clearVisuals();
  }

  // ---------- Shared AudioContext (beep, file decode, encode playback) ----------

  var shared = null;
  function sharedCtx() {
    if (!shared) shared = new (audioCtxClass())();
    if (shared.state !== 'running') shared.resume().catch(function () {});
    return shared;
  }

  function beep() {
    try {
      var ctx = sharedCtx(), t = ctx.currentTime;
      var o = ctx.createOscillator(), g = ctx.createGain();
      o.type = 'square';
      o.frequency.value = 880;
      g.gain.setValueAtTime(0.15, t);
      g.gain.exponentialRampToValueAtTime(0.001, t + 0.25);
      o.connect(g);
      g.connect(ctx.destination);
      o.start(t);
      o.stop(t + 0.25);
    } catch (e) { /* no audio output available */ }
  }

  // ---------- Visuals ----------

  var lastMode = null;
  var lastMessageAt = -Infinity;
  var lastSignalAt = -Infinity;

  function topBin(len, sr) {
    var binHz = sr / (2 * len);
    return Math.max(1, Math.min(len, Math.floor(BAND_TOP_HZ / binHz)));
  }

  function maxOf(data, from, to) {
    var m = 0;
    for (var i = from; i < to; i++) if (data[i] > m) m = data[i];
    return m;
  }

  function drawBars(freq, sr) {
    var c = ui.bars, g = c.getContext('2d'), W = c.width, H = c.height, N = 64;
    var top = topBin(freq.length, sr), bw = W / N;
    g.fillStyle = '#000';
    g.fillRect(0, 0, W, H);
    g.fillStyle = COLOR.bars;
    for (var i = 0; i < N; i++) {
      var from = Math.floor(i * top / N);
      var to = Math.max(from + 1, Math.floor((i + 1) * top / N));
      var h = maxOf(freq, from, to) / 255 * H;
      g.fillRect(i * bw + 1, H - h, bw - 2, h);
    }
    // Marker at the 18.75 kHz carrier used by the ultrasonic and spectrum modes.
    if (18750 < BAND_TOP_HZ) {
      g.fillStyle = COLOR.marker;
      g.fillRect(Math.round(18750 / BAND_TOP_HZ * W), 0, 2, H);
    }
  }

  function drawScope(time) {
    var c = ui.scope, g = c.getContext('2d'), W = c.width, H = c.height;
    g.fillStyle = '#000';
    g.fillRect(0, 0, W, H);
    g.strokeStyle = COLOR.scope;
    g.lineWidth = 2;
    g.beginPath();
    var step = time.length / W;
    for (var x = 0; x < W; x++) {
      var y = (0.5 - time[Math.floor(x * step)] * 0.5) * H;
      if (x === 0) g.moveTo(x, y); else g.lineTo(x, y);
    }
    g.stroke();
  }

  function updateStripes(freq, sr) {
    var top = topBin(freq.length, sr), N = ui.stripeBars.length;
    for (var i = 0; i < N; i++) {
      var from = Math.floor(i * top / N);
      var to = Math.max(from + 1, Math.floor((i + 1) * top / N));
      ui.stripeBars[i].style.setProperty('--level', (maxOf(freq, from, to) / 255).toFixed(3));
    }
  }

  function updateMeter(time, now) {
    var sum = 0, peak = 0;
    for (var i = 0; i < time.length; i++) {
      var v = time[i];
      sum += v * v;
      if (Math.abs(v) > peak) peak = Math.abs(v);
    }
    var db = 20 * Math.log10(Math.sqrt(sum / time.length) + 1e-9);
    var level = Math.max(0, Math.min(100, Math.round((db + 60) / 60 * 100)));
    ui.meter.style.setProperty('--level', String(level));
    ui.meter.setAttribute('aria-valuenow', String(level));
    ui.meter.classList.toggle('clip', peak >= 0.98);
    if (db > -45) lastSignalAt = now;
  }

  function updateModeLabel(now) {
    var text;
    if (lastMode && now - lastMessageAt < 4000) text = lastMode;
    else text = now - lastSignalAt < 1500 ? 'SIGNAL' : 'NO SIGNAL';
    if (ui.modeLabel.textContent !== text) ui.modeLabel.textContent = text;
  }

  function clearVisuals() {
    [ui.bars, ui.scope].forEach(function (c) {
      var g = c.getContext('2d');
      g.fillStyle = '#000';
      g.fillRect(0, 0, c.width, c.height);
    });
    ui.stripeBars.forEach(function (b) { b.style.setProperty('--level', '0'); });
    ui.meter.style.setProperty('--level', '0');
    ui.meter.setAttribute('aria-valuenow', '0');
    ui.meter.classList.remove('clip');
  }

  // ---------- Listening ----------

  var audio = null;   // { ctx, stream, analyser, sink, decoder, raf, time, freq }
  var starting = false;

  function setListening(on) {
    ui.listen.classList.toggle('listening', on);
    ui.listen.setAttribute('aria-pressed', String(on));
    ui.listen.textContent = on ? 'TAP TO STOP' : 'TAP TO LISTEN';
    ui.rec.disabled = !on;
    if (!on) {
      ui.diag.textContent = 'DIAG: NOT LISTENING';
      ui.recStatus.textContent = 'BUFFERS 20 S WHILE LISTENING';
    }
  }

  function frame() {
    if (!audio) return;
    var now = performance.now();
    audio.analyser.getFloatTimeDomainData(audio.time);
    audio.analyser.getByteFrequencyData(audio.freq);
    updateMeter(audio.time, now);
    updateModeLabel(now);
    var v = ui.visual.value, sr = audio.ctx.sampleRate;
    if (v === 'bars' || v === 'all') drawBars(audio.freq, sr);
    if (v === 'scope' || v === 'all') drawScope(audio.time);
    if (v === 'stripes' || v === 'all') updateStripes(audio.freq, sr);
    audio.raf = requestAnimationFrame(frame);
  }

  // Debug capture: a rolling buffer of raw mic samples (before any processing), kept while listening.
  var rec = null;     // { buf: Float32Array(REC_SECONDS * sr), pos, filled, sr }

  function recPush(chunk) {
    if (!rec) return;
    var b = rec.buf, n = b.length;
    if (chunk.length >= n) {
      b.set(chunk.subarray(chunk.length - n));
      rec.pos = 0;
      rec.filled = n;
      return;
    }
    var first = Math.min(chunk.length, n - rec.pos);
    b.set(chunk.subarray(0, first), rec.pos);
    if (first < chunk.length) b.set(chunk.subarray(first), 0);
    rec.pos = (rec.pos + chunk.length) % n;
    rec.filled = Math.min(n, rec.filled + chunk.length);
  }

  // Samples in time order, oldest first.
  function recSnapshot() {
    var b = rec.buf, n = b.length;
    if (rec.filled < n) return b.slice(0, rec.filled);
    var out = new Float32Array(n);
    out.set(b.subarray(rec.pos));
    out.set(b.subarray(0, rec.pos), n - rec.pos);
    return out;
  }

  function pad2(n) { return (n < 10 ? '0' : '') + n; }

  function captureName(d) {
    return 'baud-capture-' + d.getFullYear() + pad2(d.getMonth() + 1) + pad2(d.getDate()) +
      '-' + pad2(d.getHours()) + pad2(d.getMinutes()) + pad2(d.getSeconds()) + '.wav';
  }

  function saveCapture() {
    if (!rec || rec.filled === 0) { ui.recStatus.textContent = 'NOTHING BUFFERED YET'; return; }
    var samples = recSnapshot();
    var name = captureName(new Date());
    downloadBlob(new Blob([BS.toWav(samples, rec.sr)], { type: 'audio/wav' }), name);
    ui.recStatus.textContent = 'SAVED ' + name + ' (' + (samples.length / rec.sr).toFixed(1) + ' S)';
  }

  function onOff(v) { return v === undefined ? 'N/A' : (v ? 'ON' : 'OFF'); }

  // iOS may ignore the constraints we asked for, so show what the track actually reports.
  function showDiag(ctx, stream) {
    var track = stream.getAudioTracks()[0];
    var s = track && track.getSettings ? track.getSettings() : {};
    ui.diag.textContent = 'DIAG: CTX ' + ctx.sampleRate + ' HZ | MIC ' +
      (s.sampleRate === undefined ? 'N/A' : s.sampleRate + ' HZ') +
      ' | EC ' + onOff(s.echoCancellation) + ' | NS ' + onOff(s.noiseSuppression) +
      ' | AGC ' + onOff(s.autoGainControl);
  }

  // AudioWorklet from a Blob URL; ScriptProcessor if the worklet cannot load.
  // onChunk receives each raw block of mic samples.
  async function makeSink(ctx, onChunk) {
    if (ctx.audioWorklet) {
      try {
        var url = URL.createObjectURL(new Blob([WORKLET_SRC], { type: 'application/javascript' }));
        try { await ctx.audioWorklet.addModule(url); } finally { URL.revokeObjectURL(url); }
        var node = new AudioWorkletNode(ctx, 'bs-capture');
        node.port.onmessage = function (e) { onChunk(e.data); };
        return node;
      } catch (e) { /* fall through to ScriptProcessor */ }
    }
    var sp = ctx.createScriptProcessor(4096, 1, 1);
    sp.onaudioprocess = function (e) { onChunk(e.inputBuffer.getChannelData(0).slice()); };
    return sp;
  }

  async function startListening() {
    if (audio || starting) return;
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      setStatus('MICROPHONE NEEDS HTTPS');
      return;
    }
    starting = true;
    setStatus('REQUESTING MICROPHONE');
    var stream = null, ctx = null;
    try {
      stream = await navigator.mediaDevices.getUserMedia({
        audio: { channelCount: 1, echoCancellation: false, noiseSuppression: false, autoGainControl: false },
        video: false
      });
      ctx = new (audioCtxClass())();
      await ctx.resume();
      var source = ctx.createMediaStreamSource(stream);
      var analyser = ctx.createAnalyser();
      analyser.fftSize = 2048;
      analyser.smoothingTimeConstant = 0.6;
      analyser.minDecibels = -90;
      analyser.maxDecibels = -10;
      var mute = ctx.createGain();
      mute.gain.value = 0;
      mute.connect(ctx.destination);
      var decoder = new BS.StreamDecoder(ctx.sampleRate,
        function (msg, res) { acceptMessage(msg, res); },
        function (active) { if (active) lastSignalAt = performance.now(); },
        { budget: budgetSetting(), onEvent: onBlockEvent });
      rec = { buf: new Float32Array(Math.round(ctx.sampleRate * REC_SECONDS)), pos: 0, filled: 0, sr: ctx.sampleRate };
      var sink = await makeSink(ctx, function (chunk) { recPush(chunk); decoder.feed(chunk); });
      source.connect(analyser);
      source.connect(sink);
      analyser.connect(mute);
      sink.connect(mute);
      audio = {
        ctx: ctx, stream: stream, analyser: analyser, sink: sink, decoder: decoder, raf: 0,
        time: new Float32Array(analyser.fftSize),
        freq: new Uint8Array(analyser.frequencyBinCount)
      };
      showDiag(ctx, stream);
      setListening(true);
      setStatus('LISTENING');
      frame();
    } catch (err) {
      if (stream) stream.getTracks().forEach(function (t) { t.stop(); });
      if (ctx) ctx.close().catch(function () {});
      rec = null;
      var name = err && err.name ? err.name : 'ERROR';
      setStatus(name === 'NotAllowedError' ? 'MICROPHONE BLOCKED' : 'NO MICROPHONE: ' + name);
    } finally {
      starting = false;
    }
  }

  function stopListening() {
    if (!audio) return;
    var a = audio;
    audio = null;
    rec = null;
    cancelAnimationFrame(a.raf);
    a.decoder.flush(); // partial multi-pass messages are abandoned and logged as INCOMPLETE
    a.stream.getTracks().forEach(function (t) { t.stop(); });
    if (a.sink.port) a.sink.port.onmessage = null;
    a.ctx.close().catch(function () {});
    setListening(false);
    clearVisuals();
    lastMode = null;
    ui.modeLabel.textContent = 'NO SIGNAL';
    ui.progress.hidden = true;
    setStatus('READY');
  }

  // ---------- Decoded messages ----------

  // Accepts either a raw decode result (ptype/payload, from BS.decodeBuffer or StreamDecoder)
  // or an already-decoded {type, text} message.
  function toMessage(raw) {
    var m;
    try {
      m = raw && typeof raw.ptype === 'number' && raw.payload ? BS.decodeMessage(raw) : raw;
    } catch (e) { return null; }
    if (!m || TYPES.indexOf(m.type) < 0 || typeof m.text !== 'string') return null;
    return { type: m.type, text: m.text };
  }

  // raw: a decoded message, or a BS.decodeBuffer result (ptype/payload/modeName).
  // info: the decodeBuffer result handed to StreamDecoder's callback as its second argument.
  function acceptMessage(raw, info, meta) {
    var msg = toMessage(raw);
    if (!msg) return false;
    addLog(msg.type, msg.text, meta);
    lastMessageAt = performance.now();
    var src = info || raw;
    lastMode = src && src.modeName ? String(src.modeName).toUpperCase() : null;
    setStatus('RECEIVED ' + TYPE_LABEL[msg.type]);
    beep();
    if (navigator.vibrate) navigator.vibrate(200);
    return true;
  }

  // ---------- Multi-pass blocks (protocol v3) ----------

  function budgetSetting() {
    var b = Number(load(KEY.budget, BUDGET_DEFAULT));
    return BUDGETS.indexOf(b) < 0 ? BUDGET_DEFAULT : b;
  }

  // Live entries for messages still being received, keyed by the assembler key.
  var live = {};

  function progressLine(ev) {
    return 'pass ' + ev.pass + ' \u00b7 ' + ev.have + '/' + ev.total + ' bytes \u00b7 ' + ev.text;
  }

  function showProgress(ev) {
    if (ev.final) { // abandoned: keep the partial text in the log, marked INCOMPLETE
      removeLive(ev.key);
      addLog(ev.type, ev.text, { status: 'incomplete', pass: ev.pass, have: ev.have, total: ev.total });
      ui.progress.textContent = 'INCOMPLETE \u00b7 ' + progressLine(ev);
      ui.progress.hidden = false;
      return;
    }
    var entry = live[ev.key];
    if (!entry) {
      var li = el('li', { class: 'log-item', 'data-status': 'live' });
      li.dataset.type = ev.type;
      var meta = el('div', { class: 'log-meta' });
      meta.appendChild(el('span', { class: 'tag' }, TYPE_LABEL[ev.type] || ''));
      meta.appendChild(el('span', { class: 'log-status' }, 'RECEIVING'));
      li.appendChild(meta);
      var body = el('p', { class: 'log-body' }, '');
      li.appendChild(body);
      entry = live[ev.key] = { li: li, body: body };
      ui.log.insertBefore(li, ui.log.firstChild);
      ui.logEmpty.hidden = true;
    }
    entry.body.textContent = progressLine(ev);
    ui.progress.textContent = progressLine(ev);
    ui.progress.hidden = false;
  }

  function removeLive(key) {
    if (live[key]) { live[key].li.remove(); delete live[key]; }
  }

  function onBlockEvent(ev) {
    if (ev.kind === 'progress') { showProgress(ev); return; }
    if (ev.kind !== 'message') return;
    removeLive(ev.key);
    var line = 'COMPLETE (CRC ok) \u00b7 pass ' + ev.pass;
    ui.progress.textContent = line;
    ui.progress.hidden = false;
    if (!acceptMessage({ ptype: ev.ptype, payload: ev.payload }, { modeName: ev.modeName }, { status: 'complete', pass: ev.pass })) {
      ui.progress.textContent = 'BLOCKS CRC OK BUT PAYLOAD NOT VALID \u00b7 pass ' + ev.pass;
    }
  }

  // ---------- WAV drop zone ----------

  function mixToMono(buf) {
    var n = buf.length, ch = buf.numberOfChannels, out = new Float32Array(n);
    for (var c = 0; c < ch; c++) {
      var d = buf.getChannelData(c);
      for (var i = 0; i < n; i++) out[i] += d[i] / ch;
    }
    return out;
  }

  async function decodeFile(file) {
    setStatus('DECODING FILE');
    try {
      var audioBuf = await sharedCtx().decodeAudioData(await file.arrayBuffer());
      var samples = mixToMono(audioBuf);
      await new Promise(function (resolve) { setTimeout(resolve, 30); });
      var r = BS.decodeBuffer(samples, audioBuf.sampleRate, function () {});
      if (!r || !acceptMessage(r)) setStatus('NO MESSAGE IN FILE');
    } catch (err) {
      setStatus('COULD NOT READ FILE AS AUDIO');
    }
  }

  // ---------- Log ----------

  function readLog() {
    var v = load(KEY.log, []);
    if (!Array.isArray(v)) return [];
    return v.filter(function (e) {
      return e && TYPES.indexOf(e.type) >= 0 && typeof e.text === 'string' &&
        typeof e.t === 'number' && isFinite(e.t);
    }).map(function (e) {
      if (e.status !== 'complete' && e.status !== 'incomplete') delete e.status;
      return e;
    }).slice(0, LOG_MAX);
  }

  function addLog(type, text, meta) {
    var list = readLog();
    var entry = { t: Date.now(), type: type, text: text };
    if (meta) ['status', 'pass', 'have', 'total'].forEach(function (k) { if (meta[k] !== undefined) entry[k] = meta[k]; });
    list.unshift(entry);
    list.splice(LOG_MAX);
    save(KEY.log, list);
    renderLog(list);
  }

  function addField(dl, label, value, secret) {
    dl.appendChild(el('dt', null, label));
    var dd = el('dd', secret ? { class: 'secret', tabindex: '0' } : null, value);
    if (secret) dd.addEventListener('click', function () { dd.classList.toggle('revealed'); });
    dl.appendChild(dd);
  }

  function openUrl(href) {
    var u = safeUrl(href);
    if (!u) return;
    var trusted = load(KEY.trusted, []);
    if (!Array.isArray(trusted)) trusted = [];
    if (trusted.indexOf(u.host) < 0) {
      if (!confirm('Open this link?\n\n' + u.href + '\n\nYou have not opened links to ' + u.host + ' before.')) return;
      trusted.push(u.host);
      save(KEY.trusted, trusted);
    }
    window.open(u.href, '_blank', 'noopener,noreferrer');
  }

  function urlBody(text) {
    var u = safeUrl(text);
    if (!u) return el('p', { class: 'log-body' }, text);
    // No href: middle-click / context-menu "open in new tab" would skip the first-visit confirm.
    var a = el('a', { class: 'log-link', role: 'link', tabindex: '0' }, text);
    a.addEventListener('click', function (ev) { ev.preventDefault(); openUrl(u.href); });
    a.addEventListener('keydown', function (ev) {
      if (ev.key === 'Enter') { ev.preventDefault(); openUrl(u.href); }
    });
    return a;
  }

  function parseWifi(text) {
    var body = text.replace(/^WIFI:/i, '').replace(/;;$/, '');
    var f = {};
    (body.match(/(?:\\.|[^;\\])+/g) || []).forEach(function (tok) {
      var i = tok.indexOf(':');
      if (i > 0) f[tok.slice(0, i).toUpperCase()] = tok.slice(i + 1).replace(/\\(.)/g, '$1');
    });
    return f;
  }

  function wifiBody(text) {
    var f = parseWifi(text);
    var dl = el('dl', { class: 'fields' });
    addField(dl, 'SSID', f.S || '');
    addField(dl, 'AUTH', f.T || '');
    addField(dl, 'PASS', f.P || '', true);
    return dl;
  }

  function parseVcard(text) {
    var out = [];
    text.split(/\r?\n/).forEach(function (line) {
      var m = /^([A-Za-z]+)(?:;[^:]*)?:(.*)$/.exec(line);
      if (!m) return;
      var key = m[1].toUpperCase();
      if (VCARD_KEYS.indexOf(key) < 0) return;
      out.push([key, m[2].replace(/\\n/gi, '\n').replace(/\\([,;\\])/g, '$1')]);
    });
    return out;
  }

  function downloadBlob(blob, name) {
    var url = URL.createObjectURL(blob);
    var a = el('a', { href: url, download: name });
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(function () { URL.revokeObjectURL(url); }, 2000);
  }

  function vcardBody(text) {
    var fields = parseVcard(text);
    var dl = el('dl', { class: 'fields' });
    fields.forEach(function (f) { addField(dl, f[0], f[1]); });
    var fn = fields.filter(function (f) { return f[0] === 'FN'; })[0];
    var base = (fn ? fn[1] : 'contact').replace(/[^A-Za-z0-9_-]+/g, '_').slice(0, 40) || 'contact';
    var btn = el('button', { class: 'btn log-download', type: 'button' }, 'DOWNLOAD .VCF');
    btn.addEventListener('click', function () {
      // Rebuild from the fields shown above so the file holds nothing the user did not see.
      var esc = function (v) { return v.replace(/\\/g, '\\\\').replace(/[,;]/g, '\\$&').replace(/\r?\n/g, '\\n'); };
      var lines = ['BEGIN:VCARD', 'VERSION:3.0'].concat(fields.map(function (f) { return f[0] + ':' + esc(f[1]); }), ['END:VCARD']);
      downloadBlob(new Blob([lines.join('\r\n') + '\r\n'], { type: 'text/vcard' }), base + '.vcf');
    });
    var row = el('div', { class: 'btn-row' });
    row.appendChild(btn);
    var frag = document.createDocumentFragment();
    frag.appendChild(dl);
    frag.appendChild(row);
    return frag;
  }

  function renderItem(entry) {
    var li = el('li', { class: 'log-item' });
    li.dataset.type = entry.type;
    var meta = el('div', { class: 'log-meta' });
    var d = new Date(entry.t);
    meta.appendChild(el('span', { class: 'tag' }, TYPE_LABEL[entry.type]));
    if (entry.status === 'complete') meta.appendChild(el('span', { class: 'log-status' }, 'COMPLETE (CRC ok) \u00b7 pass ' + entry.pass));
    if (entry.status === 'incomplete') {
      li.dataset.status = 'incomplete';
      meta.appendChild(el('span', { class: 'log-status' }, 'INCOMPLETE \u00b7 pass ' + entry.pass + ' \u00b7 ' + entry.have + '/' + entry.total + ' bytes'));
    }
    meta.appendChild(el('time', { class: 'log-time', datetime: d.toISOString() }, d.toLocaleTimeString()));
    li.appendChild(meta);
    if (entry.status === 'incomplete') li.appendChild(el('p', { class: 'log-body' }, entry.text));
    else if (entry.type === 'url') li.appendChild(urlBody(entry.text));
    else if (entry.type === 'text') li.appendChild(el('p', { class: 'log-body' }, entry.text));
    else if (entry.type === 'wifi') li.appendChild(wifiBody(entry.text));
    else li.appendChild(vcardBody(entry.text));
    return li;
  }

  function renderLog(list) {
    list = list || readLog();
    var liveNodes = Object.keys(live).map(function (k) { return live[k].li; });
    ui.log.replaceChildren.apply(ui.log, liveNodes.concat([ui.logEmpty]));
    list.forEach(function (e) { ui.log.appendChild(renderItem(e)); });
    ui.logEmpty.hidden = list.length > 0 || liveNodes.length > 0;
  }

  // ---------- Encode tab ----------

  function encodeText() {
    var text = ui.encText.value;
    return ui.encType.value === 'url' ? text.trim() : text;
  }

  function refreshEncode() {
    var type = ui.encType.value, text = encodeText();
    var bytes = utf8Len(text), limit = ENCODE_LIMIT[type];
    var ok = bytes > 0 && bytes <= limit;
    ui.encText.placeholder = PLACEHOLDER[type];
    ui.encCount.textContent = bytes + ' / ' + limit + ' BYTES';
    ui.encPlay.disabled = !ok;
    ui.encWav.disabled = !ok;
    var showQr = type === 'url' && ok && !!safeUrl(text);
    ui.qrWrap.hidden = !showQr;
    if (showQr) {
      try { QR.draw(ui.qr, text); } catch (e) { ui.qrWrap.hidden = true; }
    }
    refreshEstimate();
  }

  // Payload, mode and passes for the current form. REPEATS 'auto' = clamp(floor(60 s / pass_airtime), 3, 8).
  function encodePlan() {
    var payload = BS.encodePayload(ui.encType.value, encodeText());
    var mode = ui.encMode.value, sel = ui.encRepeats.value;
    var repeats = sel === 'auto' ? BS.autoRepeats(payload.length, mode, ENC_SR) : Number(sel);
    return { payload: payload, mode: mode, repeats: repeats };
  }

  // Live line under the REPEATS select: payload bytes, blocks, passes, seconds per pass and in total.
  function refreshEstimate() {
    var plan = null;
    try { plan = encodePlan(); } catch (e) { plan = null; }
    if (!plan || plan.payload.length < 1) { ui.encEstimate.textContent = ''; return; }
    var n = plan.payload.length, r = plan.repeats;
    var pass = BS.passAirtime(n, plan.mode, ENC_SR), total = r * pass + 0.5 * (r - 1); // 0.5 s between passes
    ui.encEstimate.textContent = n + ' BYTES \u00b7 ' + Math.ceil(n / 32) + ' BLOCKS \u00b7 ' + r + ' PASSES \u00b7 ' +
      pass.toFixed(1) + ' S PER PASS \u00b7 ' + total.toFixed(1) + ' S TOTAL';
  }

  // One burst per 32-byte block, the whole message repeated REPEATS times with a fresh random MSGID.
  function encodeSamples() {
    var plan = encodePlan();
    var blocks = BS.buildBlocks(plan.payload, ui.encType.value, plan.mode, Math.floor(Math.random() * 256), ENC_SR, plan.repeats);
    return BS.buildPasses(blocks, plan.repeats, ENC_SR);
  }

  function encodeError(err) {
    ui.encCount.textContent = 'ERROR: ' + (err && err.message ? err.message : String(err));
  }

  // ---------- Wiring ----------

  function init() {
    runBoot();

    ui.tabs.forEach(function (t) {
      t.addEventListener('click', function () { selectTab(t.dataset.tab); });
    });

    ui.visual.addEventListener('change', function () { setVisual(ui.visual.value); });

    ui.budget.value = String(budgetSetting());
    ui.budget.addEventListener('change', function () {
      var b = Number(ui.budget.value);
      if (BUDGETS.indexOf(b) < 0) b = BUDGET_DEFAULT;
      save(KEY.budget, b);
      if (audio) audio.decoder.setBudget(b);
    });

    ui.listen.addEventListener('click', function () {
      if (audio) stopListening(); else startListening();
    });

    ui.copy.addEventListener('click', async function () {
      var list = readLog();
      if (!list.length) { setStatus('LOG IS EMPTY'); return; }
      var lines = list.map(function (e) {
        return new Date(e.t).toISOString() + ' ' + TYPE_LABEL[e.type] + ' ' + e.text;
      });
      try {
        await navigator.clipboard.writeText(lines.join('\n'));
        setStatus('LOG COPIED');
      } catch (err) {
        setStatus('COPY FAILED');
      }
    });

    ui.clear.addEventListener('click', function () {
      if (!readLog().length) return;
      if (!confirm('Clear the whole log?')) return;
      save(KEY.log, []);
      renderLog([]);
      setStatus('LOG CLEARED');
    });

    // Drop zone: click, Enter or Space opens the file picker; drag and drop also works.
    ui.drop.addEventListener('click', function (e) {
      if (e.target === ui.file) return;
      ui.file.click();
    });
    ui.drop.addEventListener('keydown', function (e) {
      if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); ui.file.click(); }
    });
    ['dragenter', 'dragover'].forEach(function (name) {
      ui.drop.addEventListener(name, function (e) {
        e.preventDefault();
        ui.drop.classList.add('dragover');
      });
    });
    ['dragleave', 'dragend', 'drop'].forEach(function (name) {
      ui.drop.addEventListener(name, function () { ui.drop.classList.remove('dragover'); });
    });
    ui.drop.addEventListener('drop', function (e) {
      e.preventDefault();
      var f = e.dataTransfer && e.dataTransfer.files[0];
      if (f) decodeFile(f);
    });
    // Stop the browser navigating to a file dropped outside the zone.
    window.addEventListener('dragover', function (e) { e.preventDefault(); });
    window.addEventListener('drop', function (e) { e.preventDefault(); });
    ui.file.addEventListener('change', function () {
      var f = ui.file.files[0];
      ui.file.value = '';
      if (f) decodeFile(f);
    });

    ui.encForm.addEventListener('submit', function (e) { e.preventDefault(); });
    ui.encType.addEventListener('change', refreshEncode);
    ui.encText.addEventListener('input', refreshEncode);
    ui.encMode.addEventListener('change', refreshEstimate);
    ui.encRepeats.addEventListener('change', refreshEstimate);

    // Playback uses an <audio> element with a WAV blob rather than Web Audio: it starts
    // reliably on the first tap (no suspended/interrupted AudioContext to resume), plays even
    // when the iPhone ring/silent switch is on, and is not routed to the earpiece while the
    // microphone is open. A second tap while playing stops it.
    var player = null, playerUrl = null;
    function stopPlayback() {
      if (player) { player.pause(); player.removeAttribute('src'); player.load(); player = null; }
      if (playerUrl) { URL.revokeObjectURL(playerUrl); playerUrl = null; }
      ui.encPlay.textContent = 'PLAY';
    }
    ui.encPlay.addEventListener('click', function () {
      if (player) { stopPlayback(); setStatus('STOPPED'); return; }
      var samples;
      try { samples = encodeSamples(); } catch (err) { encodeError(err); return; }
      playerUrl = URL.createObjectURL(new Blob([BS.toWav(samples, ENC_SR)], { type: 'audio/wav' }));
      player = new Audio(playerUrl);
      player.addEventListener('ended', function () { stopPlayback(); setStatus('DONE'); });
      ui.encPlay.textContent = 'STOP';
      setStatus('PLAYING');
      var p = player.play();
      if (p && p.catch) p.catch(function (err) { stopPlayback(); encodeError(err); });
    });

    ui.encWav.addEventListener('click', function () {
      try {
        var bytes = BS.toWav(encodeSamples(), ENC_SR);
        downloadBlob(new Blob([bytes], { type: 'audio/wav' }), 'baud-spectrum-' + ui.encType.value + '.wav');
      } catch (err) { encodeError(err); }
    });

    ui.rec.addEventListener('click', saveCapture);

    // Acoustic modes exist only if core.js exports them. Options core.js lacks are removed,
    // and ACOUSTIC BALANCED becomes the default only when it is available.
    var modes = BS.MODES || {};
    ACOUSTIC.forEach(function (m) {
      if (!Object.prototype.hasOwnProperty.call(modes, m)) {
        var opt = ui.encMode.querySelector('option[value="' + m + '"]');
        if (opt) opt.remove();
      }
    });
    if (Object.prototype.hasOwnProperty.call(modes, ACOUSTIC_DEFAULT)) ui.encMode.value = ACOUSTIC_DEFAULT;

    setVisual(load(KEY.visual, 'bars'));
    setListening(false);
    clearVisuals();
    renderLog();
    refreshEncode();
  }

  init();
})();
