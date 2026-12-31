#!/usr/bin/env bash
# Docker Compose on the production project, for a person: compose.sh ps, compose.sh logs api.
. "$(dirname "$0")/lib.sh"
compose "$@"
