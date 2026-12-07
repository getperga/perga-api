FROM nginx:1.31.9-trixie@sha256:84f7876d21d154885f99554d7ae325d8c2213f9169726ea7ab60642f2573a787

ARG ZLIB_MIN_VERSION=1:1.3.dfsg+really1.3.1-1+deb13u1
ARG GLIBC_SECURITY_VERSION=2.41-12+deb13u5
ARG KRB5_SECURITY_VERSION=1.21.3-5+deb13u2
ARG FREETYPE_SECURITY_VERSION=2.13.3+dfsg-1+deb13u2
ARG LIBGD_SECURITY_VERSION=2.3.3-14~deb13u3
ARG NGHTTP2_SECURITY_VERSION=1.64.0-1.1+deb13u2
ARG ZSTD_SECURITY_VERSION=1.5.7+dfsg-1+deb13u1
ARG SHADOW_SECURITY_VERSION=1:4.17.4-2+deb13u1
ARG OPENSSL_SECURITY_VERSION=3.5.10-1~deb13u1

# apply vendor security builds without changing the nginx release
RUN apt-get update \
    && apt-get install -y --no-install-recommends --only-upgrade zlib1g \
        libc6="$GLIBC_SECURITY_VERSION" libc-bin="$GLIBC_SECURITY_VERSION" \
        libgssapi-krb5-2="$KRB5_SECURITY_VERSION" libk5crypto3="$KRB5_SECURITY_VERSION" \
        libkrb5-3="$KRB5_SECURITY_VERSION" libkrb5support0="$KRB5_SECURITY_VERSION" \
        libfreetype6="$FREETYPE_SECURITY_VERSION" libgd3="$LIBGD_SECURITY_VERSION" \
        libnghttp2-14="$NGHTTP2_SECURITY_VERSION" libzstd1="$ZSTD_SECURITY_VERSION" \
        login.defs="$SHADOW_SECURITY_VERSION" passwd="$SHADOW_SECURITY_VERSION" \
        libssl3t64="$OPENSSL_SECURITY_VERSION" openssl="$OPENSSL_SECURITY_VERSION" \
        openssl-provider-legacy="$OPENSSL_SECURITY_VERSION" \
    && dpkg --compare-versions "$(dpkg-query -W -f='${Version}' zlib1g)" ge "$ZLIB_MIN_VERSION" \
    && rm -rf /var/lib/apt/lists/*
