# Production image: build the static site, then serve it with unprivileged nginx.
# CapRover: set the container HTTP port to 8080 (see deploy/README-security.md).

# Stage 1: build. deploy/build.mjs copies web/ runtime files to /out and adds SRI + ?v= cache busting.
FROM node:22-alpine AS build
WORKDIR /src
COPY web/ /src/web/
COPY deploy/build.mjs /src/deploy/build.mjs
RUN node deploy/build.mjs /out

# Stage 2: serve. Non-root (uid 101), listens on 8080, works with a read-only root filesystem.
FROM nginxinc/nginx-unprivileged:1.27-alpine
COPY deploy/nginx-main.conf /etc/nginx/nginx.conf
COPY deploy/nginx.conf /etc/nginx/conf.d/default.conf
COPY deploy/headers.conf /etc/nginx/snippets/headers.conf
COPY --from=build /out/ /usr/share/nginx/html/
USER 101
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=3s --start-period=5s --retries=3 \
  CMD wget -q -O /dev/null http://127.0.0.1:8080/healthz || exit 1
