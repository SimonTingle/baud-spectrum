FROM nginx:1.27-alpine
COPY deploy/nginx.conf /etc/nginx/conf.d/default.conf
COPY web/index.html web/app.js web/core.js web/qr.js web/style.css /usr/share/nginx/html/
EXPOSE 80
