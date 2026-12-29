#!/usr/bin/with-contenv bashio
bashio::log.info "Starting Home Finance ${APP_VERSION}"
cd /opt/home_finance || exit 1
exec /opt/venv/bin/python -m app.main
