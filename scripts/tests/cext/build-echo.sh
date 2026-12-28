#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../../.."
bash cexts/cext build cexts/examples/echo "$1"
