"""Make a 4-bit (group 64) round-trip copy of a checkpoint, to measure what 4-bit storage would cost in quality."""
import sys, json, shutil, torch
from pathlib import Path
from safetensors.torch import load_file, save_file
src, dst, G = Path(sys.argv[1]), Path(sys.argv[2]), int(sys.argv[3]) if len(sys.argv) > 3 else 64
dst.mkdir(parents=True, exist_ok=True)
sd = load_file(str(src / "model.safetensors"))
out, nbytes = {}, 0
for k, t in sd.items():
    x = t.float()
    if x.ndim < 2 or x.numel() < 4096:
        out[k] = t; nbytes += x.numel() * 2; continue
    flat = x.reshape(-1, G)
    s = flat.abs().amax(1, keepdim=True).clamp_min(1e-12) / 7
    q = torch.clamp(torch.round(flat / s), -7, 7)
    out[k] = (q * s).reshape(x.shape).to(t.dtype)
    nbytes += x.numel() // 2 + flat.shape[0] * 2
save_file(out, str(dst / "model.safetensors"))
for f in src.iterdir():
    if f.name not in ("model.safetensors", "state.pt"):
        shutil.copy2(f, dst / f.name)
m = json.loads((dst / "meta.json").read_text()); m["tokenizer_path"] = str(dst / m["tokenizer_file"]); (dst / "meta.json").write_text(json.dumps(m, indent=2))
print("4-bit size ~", round(nbytes / 1e6), "MB")
