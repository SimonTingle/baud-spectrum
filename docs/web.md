# Web app

The web app in `web/` decodes and encodes in the browser. No build step, no CDN and no upload. It is a ZX Spectrum-styled page with a boot screen, then the app. Files: `index.html`, `shell.html`, `style.css`, `core.js` (DSP and codec, no DOM), `test_core.mjs`. The design is in `WEB_PLAN.md`. The security rules for typed payloads are in `security.md` section 9.

## Using the app

- **Listen.** Tap **TAP TO LISTEN** and allow the microphone. Echo cancellation, noise suppression and auto gain are off, since they damage the signal. The microphone needs a secure context: serve the page over HTTPS, or use `localhost`. Browsers refuse `getUserMedia` on plain HTTP.
- **Visual menu.** Choose `bars`, `scope`, `stripes` or `all`. The choice is saved. A mode and level meter is always visible.
- **Log.** Decoded messages appear newest first. The log is kept in `localStorage`, up to 100 entries. Use the clear and copy buttons to manage it.
- **URLs.** A URL is shown as a link, and nothing is opened until you confirm. The confirm dialog shows the full sanitised URL. Confirming trusts that domain for later (TOFU, stored in `localStorage` as `bs_trusted`). Trusted domains open without a prompt.
- **Text.** Shown as plain text only.
- **WIFI and VCARD.** Fields are shown. Nothing is joined or opened. A vCard can be downloaded as `.vcf`.
- **Success feedback.** A beep and a short vibration, where the device supports it.
- **Encode tab.** Pick a type (`url`, `text`, `wifi`, `vcard`) and a mode, then type the payload. A byte counter tracks the 1024-byte limit. Play the burst, or download it as WAV. A QR code of the message is shown for URLs only.
- **WAV drop.** Drop a WAV recording on the drop zone, or tap it to choose a file. It is decoded in the page.
- **QR.** The QR generator is built in, byte mode, ECC L, versions up to 10. It is for URLs only.
- **Mobile.** The layout is mobile-first.

## Deploy to GitHub Pages

1. In the repository, go to **Settings → Pages**.
2. Set **Source** to **GitHub Actions**.
3. The workflow `.github/workflows/pages.yml` uploads `web/` as the Pages artifact. It runs on push. It does not run tests.

The site is served at the repository's Pages URL. Changes take effect after the workflow finishes.

## Tests

Core codec and DSP tests run in Node, with no browser needed:

```sh
node web/test_core.mjs
```

Playwright browser tests, in `tests_web/`, are not in the repository yet. When present, they run Chromium with a fake microphone (`--use-fake-device-for-media-stream --use-file-for-fake-audio-capture=<wav>`), serve `web/` with `python -m http.server`, and check that the log shows the decoded text.
