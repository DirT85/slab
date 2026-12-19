"""Compare the plain-JS transformer with the quantized Python reference."""
import json
import subprocess
from pathlib import Path

import pytest
import torch

from packages.genesis.pack import encode, pack_model, unpack_model
from packages.model.slab_model import SlabConfig, SlabModel

JS = Path(__file__).resolve().parents[1] / "apps/web/static/genesis.js"
NODE = """
const fs=require('fs');
const g=require(process.argv[1]);
const input=JSON.parse(fs.readFileSync(0,'utf8'));
const model=g.fromBlob(Uint8Array.from(input.blob),input.manifest);
console.log(JSON.stringify({tokens:g.generateTokens(model,input.prompt,20,0),
  encoded:g.encode(input.prompt),logits:Array.from(g.forward(model,g.encode(input.prompt)))}));
"""


@pytest.mark.parametrize("prompt", ["Once upon a time", "café"])
def test_js_python_greedy_parity(prompt):
    torch.manual_seed(47)
    model = SlabModel(SlabConfig(vocab_size=259, dim=16, n_layers=1, n_heads=2, max_seq_len=64))
    blob, manifest = pack_model(model)
    reference = unpack_model(blob, manifest)
    result = subprocess.run(["node", "-e", NODE, str(JS)],
                            input=json.dumps({"blob": list(blob), "manifest": manifest, "prompt": prompt}),
                            capture_output=True, text=True, check=True)
    browser = json.loads(result.stdout)
    assert browser["encoded"] == encode(prompt)
    ids, expected = encode(prompt), []
    with torch.inference_mode():
        logits, _ = reference(torch.tensor([ids]))
        assert torch.allclose(torch.tensor(browser["logits"]), logits[0, -1], atol=1e-5)
        for _ in range(20):
            logits, _ = reference(torch.tensor([ids]))
            token = int(logits[0, -1].argmax())
            expected.append(token)
            if token == 2:
                break
            ids.append(token)
    assert browser["tokens"] == expected
