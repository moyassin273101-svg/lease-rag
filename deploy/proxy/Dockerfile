# One image, two roles (docs/design/deployment-plan.md sections 5 and 6): the TLS reverse proxy
# with the built frontend, and the model gateway. The role is the command: "proxy" or "gateway".
# The base image is pinned by digest (nginx:alpine, nginx 1.31.11).
#
#   (cd frontend && npm ci && npm run build)
#   docker build -f deploy/proxy/Dockerfile -t lease-rag-proxy:local .
FROM nginx:alpine@sha256:25a0ee122bb000ec1286aa01f6dd34c8e01fb1a2c730e723398c513093cdc2c8

RUN apk upgrade --no-cache \
    && addgroup -S -g 10001 lease \
    && adduser -S -D -H -u 10001 -G lease -s /sbin/nologin lease \
    && rm -rf /usr/share/nginx/html/* /etc/nginx/conf.d/*

COPY deploy/proxy/start.sh deploy/proxy/proxy.conf.template deploy/proxy/gateway.conf.template /lease/
COPY frontend/dist /usr/share/nginx/html

USER 10001:10001
# Not the image's entrypoint: it edits files as root and logs every template it renders.
ENTRYPOINT ["sh", "/lease/start.sh"]
CMD ["proxy"]
