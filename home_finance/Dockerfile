FROM ghcr.io/home-assistant/base:3.24-2026.11.1

RUN apk add --no-cache python3

COPY requirements.txt /tmp/requirements.txt
RUN python3 -m venv /opt/venv \
  && /opt/venv/bin/pip install --no-cache-dir --only-binary=:all: -r /tmp/requirements.txt \
  && rm /tmp/requirements.txt

COPY app /opt/home_finance/app
COPY run.sh /run.sh
RUN chmod a+x /run.sh

ARG BUILD_VERSION=dev
ARG BUILD_ARCH=amd64
ENV APP_VERSION=${BUILD_VERSION} PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1

LABEL \
  io.hass.version="${BUILD_VERSION}" \
  io.hass.type="app" \
  io.hass.arch="${BUILD_ARCH}"

CMD [ "/run.sh" ]
