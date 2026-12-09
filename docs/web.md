# Web app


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

Browser tests, in `tests_web/test_web.mjs`, use Playwright with Chromium and a fake microphone. Playwright must be installed, and its Chromium must be available (for example, `PLAYWRIGHT_BROWSERS_PATH` set to an installed browser directory). Run them with:

```sh
node tests_web/test_web.mjs
```

The script serves `web/` on a free loopback port and generates WAV files for URL, text, WIFI and vCard messages. Each decode case launches a fresh browser with `--use-fake-device-for-media-stream --use-file-for-fake-audio-capture=<wav>`, because that flag is set at launch. It waits up to 20 seconds for the log to show the decoded text, and it fails on any page console error. A smoke test covers the Encode tab: PLAY and DOWNLOAD WAV. The URL case auto-accepts the confirm dialog, and `window.open` is stubbed. Requests to other origins are blocked. The listening-state screenshot is written to `tests_web/out/` (gitignored).

## Deploy with CapRover (Docker Swarm)
The repo root has `captain-definition` pointing at `deploy/Dockerfile` (nginx:alpine serving the output of `node deploy/build.mjs`, not raw `web/`; config in `deploy/nginx.conf`).
1. In CapRover create an app, enable **HTTPS** and **Force HTTPS** (browsers only allow the microphone on HTTPS).
2. Deploy: `caprover deploy` from the repo root (or connect the GitHub repo/branch in the app's Deployment tab).
`deploy/build.mjs <outDir>` (no deps) copies the runtime files, adds `integrity="sha384-..." crossorigin="anonymous"` to every local script/stylesheet and appends `?v=<8 hex of hash>`; it fails if a referenced file is missing. The page has no inline styles or scripts (strict CSP, no `'unsafe-inline'`); JS may set CSSOM styles (`el.style.x`) but never the `style` attribute.
3. **Container HTTP port must be 8080** (App Configs → Container HTTP Port). The default 80 gives a 502, because the unprivileged nginx listens on 8080. No separate health endpoint is used.
`nginx.conf` sets a CSP, `Permissions-Policy: microphone=(self)` and no-cache on files. `tests_web/test_web.mjs` serves the page with these same headers, so a CSP change that breaks the app fails the browser test.
