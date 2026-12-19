"""SLAB's original byte-level BPE tokenizer, trained from scratch on our corpus."""
from __future__ import annotations

import json
from pathlib import Path

from tokenizers import Tokenizer, decoders, models, pre_tokenizers, trainers

from packages.common import ARTIFACT_DIR, sha256_file

SPECIAL = ["<|pad|>", "<|bos|>", "<|eos|>", "<|unk|>"]
PAD_ID, BOS_ID, EOS_ID, UNK_ID = 0, 1, 2, 3
DEFAULT_PATH = ARTIFACT_DIR / "tokenizer" / "slab-bpe-4096.json"


def train(texts, vocab_size: int = 4096, out: Path = DEFAULT_PATH) -> Path:
    tok = Tokenizer(models.BPE(unk_token="<|unk|>"))
    tok.pre_tokenizer = pre_tokenizers.ByteLevel(add_prefix_space=False)
    tok.decoder = decoders.ByteLevel()
    trainer = trainers.BpeTrainer(
        vocab_size=vocab_size,
        special_tokens=SPECIAL,
        initial_alphabet=pre_tokenizers.ByteLevel.alphabet(),
        min_frequency=2,
        show_progress=False,
    )
    tok.train_from_iterator(texts, trainer=trainer)
    out.parent.mkdir(parents=True, exist_ok=True)
    tok.save(str(out))
    meta = {"vocab_size": tok.get_vocab_size(), "sha256": sha256_file(out), "special_tokens": SPECIAL}
    out.with_suffix(".meta.json").write_text(json.dumps(meta, indent=2))
    return out


class SlabTokenizer:
    def __init__(self, path: Path = DEFAULT_PATH):
        self.path = Path(path)
        self.tok = Tokenizer.from_file(str(self.path))
        self.vocab_size = self.tok.get_vocab_size()
        self.sha256 = sha256_file(self.path)

    def encode(self, text: str, bos: bool = False, eos: bool = False) -> list[int]:
        ids = self.tok.encode(text).ids
        return ([BOS_ID] if bos else []) + ids + ([EOS_ID] if eos else [])

    def decode(self, ids) -> str:
        return self.tok.decode([i for i in ids if i not in (PAD_ID, BOS_ID, EOS_ID)])


if __name__ == "__main__":
    from packages.datasets.tinystories import iter_texts

    p = train(iter_texts("train"))
    t = SlabTokenizer(p)
    s = "Once upon a time, there was a little cat named Tom."
    print(t.vocab_size, t.sha256[:16], t.encode(s)[:12], repr(t.decode(t.encode(s))))
