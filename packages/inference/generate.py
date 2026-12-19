"""Local SLAB inference: load a checkpoint, sample text with temperature / top-p, stream tokens."""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import torch

from packages.model.checkpoint import latest, load
from packages.model.slab_model import SlabModel
from packages.model.tokenizer_loader import tokenizer_from_checkpoint
from packages.tokenizer.bpe import BOS_ID, EOS_ID, PAD_ID, SlabTokenizer


@dataclass
class GenStats:
    tokens: int = 0
    ttft_s: float | None = None
    seconds: float = 0.0
    model_step: int = 0

    @property
    def tok_s(self) -> float:
        return self.tokens / self.seconds if self.seconds > 0 else 0.0


class GenResult:
    """Flat result for API consumers."""

    def __init__(self, text: str, stats: GenStats):
        self.text = text
        self.token_ids: list[int] = []
        self.tok_s = stats.tok_s
        self.ttft_s = stats.ttft_s or 0.0
        self.model_step = stats.model_step


class SlabGenerator:
    def __init__(self, ckpt_dir: Path | str, device: str | None = None):
        run = Path(ckpt_dir)
        if (run / "latest.json").exists():
            run = latest(run)
        self.run = run
        self.model, self.meta, _ = load(run, device="cpu")
        self.cfg = self.model.cfg
        self.model_step = int(self.meta.get("step", 0))
        if device is None:
            device = "cuda" if torch.cuda.is_available() else "cpu"
        # "auto-cpu": the 438M brain is too slow on CPU (~3 tok/s), so use the GPU in fp16 (~1 GB VRAM)
        # when at least 2.5 GB is free; otherwise stay on CPU and leave the GPU to LM Studio / training
        if device == "auto-cpu":
            device = "cpu"
            if torch.cuda.is_available():
                try:
                    if torch.cuda.mem_get_info()[0] > 2.5e9:
                        device = "cuda"
                except RuntimeError:
                    pass
        self.device = device
        self.model.to(self.device).eval()
        if self.device == "cuda":
            self.model.half()
        self.tok = tokenizer_from_checkpoint(run)

    @torch.inference_mode()
    def sample(self, prompt: str, max_new_tokens: int = 128, temperature: float = 0.8, top_p: float = 0.95,
               seed: int | None = None, stop: str | None = None) -> tuple[str, GenStats]:
        gen = torch.Generator(device=self.device)
        if seed is not None:
            gen.manual_seed(seed)
        ids = self.tok.encode(prompt, bos=True)[: self.cfg.max_seq_len - 1] or [BOS_ID]
        x = torch.tensor([ids], dtype=torch.long, device=self.device)
        stats = GenStats(model_step=self.model_step)
        out: list[int] = []
        t0 = time.time()
        p = 1.0 - top_p
        while x.shape[1] < self.cfg.max_seq_len and len(out) < max_new_tokens:
            logits, _ = self.model(x)
            nxt = logits[0, -1].float()
            if temperature <= 1e-6:
                tok_id = int(nxt.argmax())
            else:
                probs = torch.softmax(nxt / temperature, dim=-1)
                s, i = probs.sort(descending=True)
                cum = s.cumsum(0)
                keep = cum < p
                if keep.any():
                    s, i, cum = s[keep], i[keep], cum[keep]
                tok_id = int(i[torch.multinomial(s / s.sum(), 1, generator=gen)])
            if not stats.tokens:
                stats.ttft_s = time.time() - t0
            out.append(tok_id)
            stats.tokens += 1
            if tok_id == EOS_ID:
                break
            if stop and stop in self.tok.decode(out):
                break
            x = torch.cat([x, torch.tensor([[tok_id]], device=self.device)], dim=1)
        stats.seconds = time.time() - t0
        decoded = self.tok.decode(out)
        return GenResult(decoded.split(stop, 1)[0] if stop else decoded, stats)

    def stream(self, prompt: str, max_new_tokens: int = 128, temperature: float = 0.8, top_p: float = 0.95,
               on_token: Callable[[str], None] | None = None) -> tuple[str, GenStats]:
        """Generate like sample() but call on_token for each decoded token as it is produced."""
        gen = torch.Generator(device=self.device)
        ids = self.tok.encode(prompt, bos=True)[: self.cfg.max_seq_len - 1] or [BOS_ID]
        x = torch.tensor([ids], dtype=torch.long, device=self.device)
        stats = GenStats(model_step=self.model_step)
        out: list[int] = []
        t0 = time.time()
        while x.shape[1] < self.cfg.max_seq_len and len(out) < max_new_tokens:
            logits, _ = self.model(x)
            nxt = logits[0, -1].float()
            probs = torch.softmax(nxt / temperature if temperature > 1e-6 else nxt, dim=-1)
            tok_id = int(probs.argmax()) if temperature <= 1e-6 else int(torch.multinomial(probs, 1, generator=gen))
            if not stats.tokens:
                stats.ttft_s = time.time() - t0
            out.append(tok_id)
            stats.tokens += 1
            piece = self.tok.decode([tok_id])
            if on_token and piece:
                on_token(piece)
            if tok_id == EOS_ID:
                break
            x = torch.cat([x, torch.tensor([[tok_id]], device=self.device)], dim=1)
        stats.seconds = time.time() - t0
        return GenResult(self.tok.decode(out), stats)


if __name__ == "__main__":
    import sys

    g = SlabGenerator(sys.argv[1] if len(sys.argv) > 1 else "checkpoints/smoke", device="auto-cpu")
    text, st = g.sample("Once upon a time", max_new_tokens=48, seed=7)
    print(repr(text))
    print(f"{st.tokens} tokens, {st.tok_s:.1f} tok/s, ttft {st.ttft_s:.3f}s")
