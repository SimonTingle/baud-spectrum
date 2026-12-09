# Production container hardening

Files: `deploy/Dockerfile`, `deploy/nginx-main.conf` (http context), `deploy/nginx.conf` (server block),
`deploy/headers.conf` (security headers, included in every location).

## What each protection does

| Protection | Where | Effect |
|---|---|---|
| Multi-stage build | Dockerfile | Node 22 builds the site with `deploy/build.mjs` (SRI + `?v=` cache busting). Final image is `nginx-unprivileged:1.27-alpine` with no Node toolchain. |
| Non-root, port 8080 | Dockerfile | Runs as uid 101. Cannot bind port 80. |
| Read-only root fs | nginx-main.conf | All pid and temp paths are under `/tmp`. Run with a tmpfs there. |
| `server_tokens off` | nginx-main.conf | No nginx version in headers or error pages. |
| Method filter | nginx.conf | Only GET, HEAD, OPTIONS. Others get 405. |
| Scanner drop (444) | nginx.conf | Dotfiles (`/.env`, `/.git`), WordPress/phpMyAdmin/admin/CGI paths, and `*.php *.sql *.bak *.yml *.env` etc. close the connection with no response. |
| Rate limit | nginx-main.conf, nginx.conf | 10 req/s per client IP, burst 20 (40 for static assets). Excess gets 429. |
| Connection limit | nginx.conf | 20 concurrent connections per client IP. |
| Real client IP | nginx-main.conf | `X-Forwarded-For` from private ranges (10/8, 172.16/12, 192.168/16) is trusted, so rate limits key on the visitor, not CapRover's proxy. |
| Body and timeouts | nginx-main.conf | `client_max_body_size 1k`, small header and body buffers, 10 s header/body timeouts, 15 s keepalive. Slow-client and oversized-request protection. |
| gzip | nginx-main.conf | Text, JS, CSS, SVG, JSON, XML. Brotli is not in the stock image (needs `ngx_brotli`). |
| Caching | nginx.conf | HTML: `no-cache`. Assets (`?v=`): 1 year, immutable. robots/sitemap/security.txt/manifest/icons: 1 h. |
| Security headers | headers.conf | HSTS (2 years, includeSubDomains, preload), strict CSP, nosniff, no-referrer, Permissions-Policy, COOP/CORP same-origin, X-Frame-Options DENY. |
| Health check | Dockerfile, nginx.conf | `GET /healthz` returns `ok`. |

Crawlers: there is no user-agent rule, so Googlebot and Bingbot are not blocked. They are subject only to the generic per-IP limits. Static assets get a larger burst.

Limitation: the 444 scanner drops run in the rewrite phase, before `limit_req`, so repeated scanner hits are not rate-limited by nginx. Plain nginx cannot count 4xx responses per IP. Use the response plan below for that.

## Run it

Ports: the container listens on **8080**. In CapRover, set the app's container HTTP port to 8080 (App > HTTP Settings). `captain-definition` has no port field, so this is set in the UI.

Read-only root filesystem:

```sh
docker run --read-only --tmpfs /tmp -p 8080:8080 <image>
```

Docker Swarm / `docker service create`:

```sh
docker service create --name spectrum --read-only \
  --mount type=tmpfs,destination=/tmp \
  --publish published=8080,target=8080 <image>
```

CapRover: CapRover does not expose a read-only setting in the UI. The image runs non-root and writes only under `/tmp`. To make `/tmp` a tmpfs in CapRover, use a Swarm service spec or a stack file with `read_only: true` and `tmpfs: [/tmp]`. Without that, the image still works, since `/tmp` is writable inside the container.

The `docker-entrypoint.sh` IPv6 step tries to edit `/etc/nginx/conf.d/default.conf`. That file is root-owned, so the step logs a harmless "can not modify" notice and continues.

## How to check

- Headers: `curl -sI https://<host>/` and check each header is present. Then run the domain through https://securityheaders.com.
- HSTS preload: submit the domain at https://hstspreload.org once it is served over HTTPS for a while. Preload is hard to undo.
- Method and scanner behaviour: `curl -X POST -I https://<host>/` should return 405. `curl https://<host>/.env` should show an empty reply or connection reset (444).
- Rate limit: send about 100 requests in a second. Some should return 429.
- Logs: `docker service logs spectrum` (or the CapRover app log). Lines include the real client IP, status and `xff=`.
- Local dry run: `docker build -f deploy/Dockerfile -t spectrum .` then `docker run --rm --read-only --tmpfs /tmp -p 8080:8080 spectrum`, then `curl -i localhost:8080/healthz`.

## Response plan if under attack

1. Check logs for the source: `grep -c ' 429 ' ...` or look at top client IPs. Confirm whether the traffic is one host or many.
2. Tighten the limit: in `deploy/nginx-main.conf` lower `rate=10r/s` to `rate=2r/s`, and in `deploy/nginx.conf` lower `burst=20`. Rebuild and redeploy.
3. Block abusive ranges at the edge, not in the container: CapRover's firewall (ufw/iptables on the host), or the cloud provider's firewall/security group.
4. Turn on Cloudflare (or another CDN/WAF) in front: proxy the domain, enable bot fight mode and rate-limit rules. If Cloudflare is in front, the `real_ip` trust list must include Cloudflare ranges, or `X-Forwarded-For` will show Cloudflare's IPs. Otherwise every visitor shares one rate-limit bucket.
5. If the origin is hit directly and bypasses the edge, restrict the origin to the edge IP ranges.
