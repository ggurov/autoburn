#!/bin/sh
set -eu

# The container deliberately has no Docker socket and runs as the non-root
# autoburn user. The entrypoint only initialises writable state and execs the
# requested autoburn command.
mkdir -p "${AUTOBURN_DATA:-/data}" "${AUTOBURN_CONFIG:-/config}"
if [ ! -f "${AUTOBURN_DATA:-/data}/state.db" ]; then
  autoburn init --quiet || true
fi

exec autoburn "$@"
