# Nginx do GoblinShift com o build da SPA (docs/GoblinShiftPlan.md, 2.2, 3.6 e 3.8). A imagem leva
# o build e a configuração que o serve juntos, para os dois nunca divergirem num deploy.
#
# Bases fixadas pelo digest do índice multiplataforma (amd64 na VPS e na CI, arm64 no Mac).
FROM --platform=$BUILDPLATFORM node:26.13.1-trixie-slim@sha256:abe7e5a82b61a8ef67b315b85497c9e65173387ccf2f4a029248184b8e020be5 AS build
WORKDIR /web
COPY web/package.json web/package-lock.json ./
COPY web/vendor/picomatch-4.0.7-backport4.tgz ./vendor/
# --ignore-scripts: nenhuma dependência precisa de script de instalação para o build.
RUN npm ci --ignore-scripts --no-audit --no-fund
COPY web/ ./
# Termos e privacidade entram no build a partir de docs/legal/ (web/src/legal), a fonte única.
COPY docs/legal/ /docs/legal/
COPY docs/acessibilidade.md /docs/acessibilidade.md
RUN npm run build

FROM nginx:1.31.0@sha256:800e7c98538c6bf725f5177e841aa720ae0ed1c378bbea368b6330bfe18a36b3
# Fixed Debian security updates; the scanned image digest is the release boundary.
RUN apt-get update -q \
 && DEBIAN_FRONTEND=noninteractive apt-get install -yq --no-install-recommends --only-upgrade \
      curl=8.14.1-2+deb13u7 libcurl4t64=8.14.1-2+deb13u7 libexpat1=2.9.0-1~deb13u1 libbrotli1=1.1.0-2+deb13u1 \
      apt=3.0.4 libapt-pkg7.0=3.0.4 zlib1g=1:1.3.dfsg+really1.3.1-1+deb13u1 \
      libgssapi-krb5-2=1.21.3-5+deb13u2 libk5crypto3=1.21.3-5+deb13u2 libkrb5-3=1.21.3-5+deb13u2 libkrb5support0=1.21.3-5+deb13u2 \
      libzstd1=1.5.7+dfsg-1+deb13u1 \
      libssl3t64=3.5.10-1~deb13u1 openssl=3.5.10-1~deb13u1 openssl-provider-legacy=3.5.10-1~deb13u1 \
      libc6=2.41-12+deb13u6 libc-bin=2.41-12+deb13u6 \
 && rm -rf /var/lib/apt/lists/*
# Liga o pacote do GHCR ao repositório: ele herda a visibilidade e o acesso do Actions.
LABEL org.opencontainers.image.source=https://github.com/BipoXDXD/GoblinShift
# Só variáveis GS_* entram no template; as do Nginx ($uri, $host…) ficam intactas.
ENV NGINX_ENVSUBST_FILTER=^GS_ \
    GS_DOMAIN=_
RUN rm /etc/nginx/conf.d/default.conf /usr/share/nginx/html/*
COPY docker/nginx/templates/ /etc/nginx/templates/
COPY docker/nginx/snippets/ /etc/nginx/snippets/
COPY --from=build /web/dist/ /usr/share/nginx/html/
