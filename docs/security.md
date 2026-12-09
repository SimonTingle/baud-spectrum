# baud-spectrum security model

baud-spectrum turns sound into a web link and opens it. Anyone who can play audio into the listener's microphone can try to send a URL. The design therefore treats every decoded byte as hostile input and limits what a decoded URL can do.

## Threat model

In scope:

- Malformed or hostile frames: corrupted audio, random noise, crafted bytes.
- Repeated or flooded URLs, including a burst copy that repeats a URL.
- Unexpected schemes, credentials and hostnames in URLs.
- Pages the user has not yet judged, opened without a prompt.

Out of scope, by design:

- **No encryption.** The audio channel is open. Anyone in earshot can read and send.
- **No authentication.** A frame does not prove who made it.
- **No anti-replay.** A recording can be played again later and decodes the same way.

The consequence is that a URL that decodes correctly is only as trustworthy as the first confirmation the user gave. Use `trust: tofu` only on a listener you control.

## 1. Strict URL validation (`rx/security.py`)

Every decoded URL passes `security.validate` before it is shown, stored or opened. Encoding also validates, so the sender cannot produce a URL the listener would reject.

Accepted:

- Scheme `http` or `https` only.
- A plain hostname: IDNA-encoded to ASCII, each label `[a-z0-9-]`, at most 63 characters per label, no leading or trailing hyphen.
- Optional port.
- Total length at most 256 characters after sanitisation.

Rejected:

- Any other scheme, including `javascript:`, `file:`, `data:`, `mailto:` and `intent:`.
- Userinfo (`user@host`), which is a common phishing form.
- Control characters anywhere in the input. Leading and trailing whitespace and control characters are stripped, not rejected.
- Missing host, invalid port, unparseable URL, empty input.

Path, query and fragment are percent-encoded with a fixed safe set. Bare `%` is escaped, so the sanitised form is unambiguous.

Payload decoding (`codec/prefix.py`) also rejects control bytes and unknown prefix codes. These fail before the URL reaches `validate`.

## 2. Frame integrity

A frame must pass, in order: Reed-Solomon recovery (up to 16 byte errors per 255-byte block), `BS` magic, a known version, a known mode, a length field that matches the actual size, and CRC-16. Failures are logged with a reason and discarded. See `protocol.md` section 2.

FEC and CRC detect corruption. They are not secrets and do not stop an attacker from forging a frame. The rule above is about validity, not authenticity.

## 3. Trust on first use (`rx/opener.py`, `rx/history.py`)

The default policy is `trust: tofu`:

1. A URL whose domain is already in `trusted.txt` opens without a prompt.
2. Any other URL calls `confirm(url)`. The user sees the full sanitised URL.
3. If the user says yes, the domain is added to `trusted.txt` and the URL opens.
4. If the user says no, nothing is opened. The decision is recorded in the history.

Trust is per exact hostname. `www.example.com` and `example.com` are separate entries. Trusting a domain allows any URL on it, on any path, to open silently later.

With any `trust` value other than `tofu`, every URL is confirmed, and nothing is written to `trusted.txt`.

`trusted.txt` lives beside `history.json`. It holds one lowercase domain per line. Lines starting with `#` are comments.

## 4. Rate limiting and de-duplication

Three separate controls run in `Opener.maybe_open` and in the listener:

| Control | Default | Effect |
|---------|---------|--------|
| Burst-pair window (listener) | 2.0 s | The identical second copy of a transmission is ignored |
| `dedupe_s` | 30 s | The same sanitised URL is not handled again within this time |
| `min_interval_s` | 5 s | At least this long between two browser opens. Further URLs in that window are dropped, not queued |

The de-duplication check runs before the confirm prompt. The same URL therefore cannot raise a second prompt within `dedupe_s`.

The rate limit drops a URL. It does not defer it. A URL that arrives in the window is lost, and the user must send it again.

## 5. Confirmation and threading

`confirm` is called from `asyncio.to_thread`, so a blocking dialog does not stop audio processing. The confirm callback is the only gate between a decoded URL and the browser. A confirm callback that always returns `True` gives no protection.

`webbrowser.open` is the only action taken. Failures are logged and do not raise into the audio loop.

## 6. Logging and history

- `history.json` holds one JSON object per decision: timestamp, URL, domain, and whether it was opened. It stores full URLs in plain text, including query strings. Treat it as private.
- The log file (`log_path`) records rejected frames and their reasons, rate-limit events and browser failures. Rotation is 1 MB x 3.
- In daemon mode the log file also records every decoded URL in full (`decoded URL: ...`) and every pending URL in full. Anyone who can read the log can read the links.
- Audio is never logged.

## 7. Daemon mode (`listen --daemon`)

Daemon mode is a headless listener with no UI and no prompt. Its confirm callback always returns `False`, so:

- A URL on a **trusted** domain opens as usual.
- A URL on any **untrusted** domain is logged as `pending (untrusted domain, not opened)`, recorded in `history.json` with `opened: false`, and dropped.

Pending URLs are not queued. A queue would let a later, unrelated event open a link the user never saw in context. To open a new domain, run `listen` in the TUI or GUI once and confirm it. The domain is then trusted for daemon mode too.

The first `listen --daemon` also writes a login entry (see `usage.md`). `install-autostart --uninstall` removes it.

## 8. Design choices recorded

- **No encryption, signing or anti-replay, by design.** Dedupe and rate limits reduce the effect of replayed audio but do not prevent it.
- **Confirmation before automation.** The first URL per domain is always a human decision. Silent opens happen only after that decision.

## 9. Typed payloads

Protocol v2 frames carry a TYPE byte: `0` URL, `1` TEXT, `2` WIFI, `3` VCARD. Any other value is rejected. Only TYPE `0` can reach the browser opener. The other types are decoded, validated, shown and logged. Nothing else is done with them.

- **Size.** Non-URL payloads are at most 1024 bytes of UTF-8. Encoders refuse larger input. Decoders reject larger payloads before parsing them.
- **Sanitisation.** On encode, Unicode control and format characters (category `C`) are stripped, except `\n` and `\t`. On decode, the same characters make the frame invalid. They are never silently stripped, so the listener shows exactly what was validated.
- **TEXT is plain text only.** Content is UTF-8 with no markup, and it is not interpreted. The web app inserts it with `textContent`. It is never turned into a link, copied to the clipboard, or passed to the OS. A URL typed inside a TEXT payload is displayed as text and is not opened.
- **WIFI is displayed, never acted on.** The format must be exactly `WIFI:T:<auth>;S:<ssid>;P:<pass>;;`, with fields in that order. `T` is `WPA`, `WEP` or `nopass`. The SSID is 1 to 32 bytes. A password is required unless `T:nopass`. Escapes are limited to `\ ; , : "`. The listener shows the SSID, auth type and password. It does not join a network.
- **VCARD is displayed, never acted on.** The card must begin with `BEGIN:VCARD` and `VERSION:3.0`, and end with `END:VCARD`. It must contain an `FN` line. Allowed properties are only `FN`, `TEL`, `EMAIL`, `ORG`, `URL` and `NOTE`. Property parameters are limited to simple tokens. Any other property is rejected. The `URL` property is displayed as text and is not opened. The web app's `.vcf` download is an explicit user action that saves a file. It does not open the card.
- **Dedupe still applies.** The burst-pair window (section 4) applies to typed payloads too. Repeats are ignored.
- **No opener path.** Non-URL payloads never reach `Opener`, `confirm` or `webbrowser.open`. In the listener they are logged as `decoded <TYPE> payload (not opened)`.
