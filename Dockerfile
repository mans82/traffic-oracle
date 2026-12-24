FROM alpine:3.20

ARG VERSION=dev
ARG REVISION=unknown
ARG IMAGE_SOURCE=

LABEL org.opencontainers.image.title="traffic-oracle-fetcher" \
      org.opencontainers.image.description="Traffic Oracle fetcher — travel times and taxi price collection" \
      org.opencontainers.image.version="${VERSION}" \
      org.opencontainers.image.revision="${REVISION}" \
      org.opencontainers.image.source="${IMAGE_SOURCE}"

RUN apk add --no-cache \
    python3 \
    py3-pip \
    tzdata

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir --break-system-packages -r requirements.txt

COPY fetch.py version.yaml ./
COPY traffic_oracle ./traffic_oracle

CMD ["python3", "-m", "traffic_oracle.serve"]