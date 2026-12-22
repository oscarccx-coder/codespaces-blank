#!/usr/bin/env bash
# Run on an owner-provisioned Linux machine with reviewed Ollama and GPU drivers.
# Does not install, pull a model, open ports, provision or purchase resources.
set -euo pipefail
if ! command -v ollama >/dev/null; then
  echo "Install the reviewed Ollama package/image before running this launcher." >&2
  exit 2
fi
export OLLAMA_HOST=127.0.0.1:11434
export OLLAMA_NO_CLOUD=1
export OLLAMA_NUM_PARALLEL=1
export OLLAMA_MAX_LOADED_MODELS=1
# Keep models on the mounted private disk by configuring OLLAMA_MODELS separately.
echo "Starting private Ollama. Only SSH forwarding should expose this port."
exec ollama serve
