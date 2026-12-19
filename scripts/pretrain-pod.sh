#!/usr/bin/env bash
# Runs ON the rented GPU pod (RunPod "PyTorch" template; code copied to /workspace/slab).
# Prepares FineWeb-Edu tokens, then trains under a hard time budget. Safe to re-run: every step
# resumes (downloads, tokenizer, token files, checkpoints).
#
#   bash scripts/pretrain-pod.sh [HOURS] [FILES] [PRESET]
#   defaults:                     7       7       web-235m
#
# Logs: /workspace/logs/{prepare,train}.log   Results: /workspace/run/step_*/
set -euo pipefail
HOURS=${1:-7}
FILES=${2:-7}
PRESET=${3:-web-235m}
LR=${4:-6e-4}
cd /workspace/slab
mkdir -p /workspace/logs

python -c "import torch, sys; assert torch.cuda.is_available(), 'no GPU'; print(torch.__version__, torch.cuda.get_device_name(0))"
# tokenizers 1.0 dropped `trainers`; tolerate pip refusing a re-run (PEP 668) as long as imports work
pip install -q --no-input --break-system-packages numpy "tokenizers==0.23.3" pyarrow safetensors 2>&1 | tail -2 || true
python -c "import numpy, tokenizers, pyarrow, safetensors; from tokenizers import trainers"

echo "== prepare $(date -u +%FT%TZ)" | tee -a /workspace/logs/prepare.log
python -m packages.datasets.fineweb_edu --out /workspace/fineweb --files "$FILES" 2>&1 | tee -a /workspace/logs/prepare.log

RESUME=""
ls /workspace/run/step_* >/dev/null 2>&1 && RESUME="--resume"
echo "== train $(date -u +%FT%TZ) $RESUME" | tee -a /workspace/logs/train.log
python -m apps.pretrain.train --data /workspace/fineweb --out /workspace/run \
  --preset "$PRESET" --hours "$HOURS" --lr "$LR" --compile $RESUME 2>&1 | tee -a /workspace/logs/train.log
echo "== done $(date -u +%FT%TZ)" | tee -a /workspace/logs/train.log
