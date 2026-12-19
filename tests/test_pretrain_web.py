"""Web pretraining pipeline: prepare (no network: fake parquet shard) + a few CPU training steps + resume."""
import json

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from packages.datasets import fineweb_edu as fw
from apps.pretrain import train as pt


def _fake_shard(raw, n=600):
    raw.mkdir(parents=True, exist_ok=True)
    words = "solana validator block slot token account program stake vote leader the a of to and is".split()
    rng = np.random.default_rng(0)
    texts = [" ".join(rng.choice(words, size=rng.integers(20, 80))) + f" doc{i}." for i in range(n)]
    pq.write_table(pa.table({"text": texts, "id": [str(i) for i in range(n)]}), raw / fw.shard_name(0),
                   row_group_size=100)
    return texts


def _prepare(tmp_path, monkeypatch, vocab=300):
    texts = _fake_shard(tmp_path / "raw")
    monkeypatch.setattr(fw, "download", lambda out, n, log=print: [out / "raw" / fw.shard_name(0)])
    real = fw.train_tokenizer
    monkeypatch.setattr(fw, "train_tokenizer", lambda paths, out, docs, log=print: real(paths, out, docs, vocab=vocab, log=log))
    return texts, fw.prepare(tmp_path, files=1, tok_docs=300, val_docs=50, log=lambda *a: None)


def test_prepare_splits_and_manifest(tmp_path, monkeypatch):
    texts, m = _prepare(tmp_path, monkeypatch)
    assert m["license"] == "ODC-By-1.0" and m["revision"] == fw.REVISION
    assert m["splits"]["val"]["docs"] == 50 and m["splits"]["train"]["docs"] == len(texts) - 50
    train = np.fromfile(tmp_path / "train.bin", dtype=np.uint16)
    val = np.fromfile(tmp_path / "val.bin", dtype=np.uint16)
    assert len(train) == m["splits"]["train"]["tokens"] and len(val) == m["splits"]["val"]["tokens"]
    assert (train == fw.EOS_ID).sum() == len(texts) - 50  # one EOS per train document
    from tokenizers import Tokenizer
    tok = Tokenizer.from_file(str(tmp_path / m["tokenizer"]["path"]))
    first_val = tok.decode(val[: np.argmax(val == fw.EOS_ID)].tolist())
    assert first_val == texts[0]  # val = first docs of the last shard, round-trips exactly
    # rerun reuses everything (resumable)
    m2 = fw.prepare(tmp_path, files=1, tok_docs=300, val_docs=50, log=lambda *a: None)
    assert m2["splits"] == m["splits"]


def test_pretrain_runs_saves_and_resumes(tmp_path, monkeypatch):
    _, m = _prepare(tmp_path / "data", monkeypatch)
    monkeypatch.setitem(pt.PRESETS, "unit", dict(vocab_size=m["tokenizer"]["vocab_size"], dim=32,
                                                  n_layers=2, n_heads=2, max_seq_len=32))
    out = tmp_path / "run"
    args = ["--data", str(tmp_path / "data"), "--out", str(out), "--preset", "unit", "--micro-batch", "4",
            "--tokens-per-step", "128", "--eval-every", "5", "--eval-iters", "2", "--warmup", "3", "--max-steps", "8"]
    pt.main(args)
    ck = sorted(out.glob("step_*"))[-1]
    meta = json.loads((ck / "meta.json").read_text())
    assert meta["step"] == 8 and meta["dataset"]["license"] == "ODC-By-1.0"
    assert (ck / meta["tokenizer_file"]).exists()
    rows = [json.loads(l) for l in (out / "history.jsonl").read_text().splitlines()]
    assert any("val_loss" in r for r in rows) and "final_val_loss" in rows[-1]
    pt.main(args[:-1] + ["12", "--resume"])
    assert json.loads((sorted(out.glob("step_*"))[-1] / "meta.json").read_text())["step"] == 12


def test_pretrain_extend_continues_a_finished_run(tmp_path, monkeypatch):
    _, m = _prepare(tmp_path / "data", monkeypatch)
    monkeypatch.setitem(pt.PRESETS, "unit", dict(vocab_size=m["tokenizer"]["vocab_size"], dim=32,
                                                  n_layers=2, n_heads=2, max_seq_len=32))
    out = tmp_path / "run"
    args = ["--data", str(tmp_path / "data"), "--out", str(out), "--preset", "unit", "--micro-batch", "4",
            "--tokens-per-step", "128", "--eval-every", "5", "--eval-iters", "2", "--warmup", "3"]
    pt.main(args + ["--max-steps", "8"])
    ck = sorted(out.glob("step_*"))[-1]
    meta = json.loads((ck / "meta.json").read_text())
    meta["total_steps"] = 8  # schedule finished
    (ck / "meta.json").write_text(json.dumps(meta))
    pt.main(args + ["--max-steps", "40", "--resume"])
    assert json.loads((sorted(out.glob("step_*"))[-1] / "meta.json").read_text())["step"] == 8
    pt.main(args + ["--max-steps", "40", "--resume", "--extend"])
    meta = json.loads((sorted(out.glob("step_*"))[-1] / "meta.json").read_text())
    assert meta["step"] == 40 and meta["total_steps"] == 40
    rows = [json.loads(l) for l in (out / "history.jsonl").read_text().splitlines() if '"lr"' in l]
    assert abs([r for r in rows if r["step"] == 10][-1]["lr"] - 6e-4 * 2 / 3) < 1e-9  # fresh warm-up
