# Caddy with layer4 (TCP/SNI proxy) and the OVH DNS provider (ACME DNS-01).
# Built on the host by Doco-CD (registry.codewalker.dev is not resolvable from hyperdrive).
# caddy-l4 has no release since v0.1.3, so it is pinned to a master commit (2026-12-03).
FROM docker.io/library/caddy:2.11.9-builder@sha256:8e55b867a920d1aa86d7889e73a4e06740443d6d8d7c85580f648af860c6169c AS builder
RUN xcaddy build \
    --with github.com/mholt/caddy-l4@83261eddca6a4a20bcdb8790f6393d9e6f140abf \
    --with github.com/caddy-dns/ovh@v1.1.1

FROM docker.io/library/caddy:2.11.9-alpine@sha256:003a97808e781aa9f7e75cc2f43d34d461099031faf5e20faefb9f61126836f0
COPY --from=builder /usr/bin/caddy /usr/bin/caddy
RUN caddy list-modules | grep -qx layer4 && caddy list-modules | grep -qx dns.providers.ovh
