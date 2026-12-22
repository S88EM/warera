ARG BUILD_FROM=ghcr.io/home-assistant/base:latest
FROM ${BUILD_FROM}

ENV LANG=C.UTF-8
ENV PYTHONUNBUFFERED=1

WORKDIR /app

# Install Python 3, pip and tools via apk
RUN apk add --no-cache \
    python3 \
    py3-pip \
    py3-setuptools \
    py3-wheel \
    curl \
    jq \
    tar \
    ca-certificates \
    py3-pillow

# Install wgcf & wireproxy for optional built-in Cloudflare WARP SOCKS5 proxy
RUN ARCH="$(uname -m)" && \
    case "${ARCH}" in \
        x86_64|amd64)   WGCF_ARCH="amd64"; WP_ARCH="amd64" ;; \
        aarch64|arm64)  WGCF_ARCH="arm64"; WP_ARCH="arm64" ;; \
        armv7l|armv7)   WGCF_ARCH="armv7"; WP_ARCH="arm" ;; \
        armv6l|armhf)   WGCF_ARCH="armv6"; WP_ARCH="arm" ;; \
        i386|i686)      WGCF_ARCH="386";   WP_ARCH="386" ;; \
        *)              WGCF_ARCH="amd64"; WP_ARCH="amd64" ;; \
    esac && \
    WGCF_URL="$(curl -fsSLI -o /dev/null -w '%{url_effective}' https://github.com/ViRb3/wgcf/releases/latest)" && \
    WGCF_VER="${WGCF_URL##*/v}" && \
    curl -fsSL "https://github.com/ViRb3/wgcf/releases/download/v${WGCF_VER}/wgcf_${WGCF_VER}_linux_${WGCF_ARCH}" -o /usr/local/bin/wgcf && \
    chmod +x /usr/local/bin/wgcf && \
    curl -fsSL "https://github.com/pufferffish/wireproxy/releases/latest/download/wireproxy_linux_${WP_ARCH}.tar.gz" -o /tmp/wireproxy.tar.gz && \
    tar -xzf /tmp/wireproxy.tar.gz -C /usr/local/bin wireproxy && \
    chmod +x /usr/local/bin/wireproxy && \
    rm -f /tmp/wireproxy.tar.gz

# Install dependencies with break-system-packages for Alpine 3.19+
COPY requirements.txt /app/
RUN pip3 install --no-cache-dir --break-system-packages -r requirements.txt

# Copy all application code
COPY . /app/
RUN chmod +x /app/run.sh

CMD [ "/app/run.sh" ]
