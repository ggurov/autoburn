#!/bin/sh
set -eu

# The container deliberately has no Docker socket and runs as the non-root
# autoburn user. The entrypoint only initialises writable state and execs the
# requested autoburn command.
mkdir -p "${AUTOBURN_DATA:-/data}" "${AUTOBURN_CONFIG:-/config}"

# Keep OMP's MAR-managed config, keys and sessions across container upgrades.
# PI_CODING_AGENT_DIR points at this path; the symlink keeps the standard
# `omp` / `curl .../config.sh | sh` home layout working.
OMP_HOME="${AUTOBURN_OMP_HOME:-/data/omp-home}"
OMP_STATE="${OMP_HOME}/.omp"
mkdir -p "${OMP_STATE}"
chmod 700 "${OMP_STATE}"
if [ -d "${HOME}/.omp" ] && [ ! -L "${HOME}/.omp" ]; then
  cp -a "${HOME}/.omp/." "${OMP_STATE}/" 2>/dev/null || true
  rm -rf "${HOME}/.omp"
fi
ln -sfn "${OMP_STATE}" "${HOME}/.omp"

if [ ! -f "${AUTOBURN_DATA:-/data}/state.db" ]; then
  autoburn init --quiet || true
fi

exec autoburn "$@"
