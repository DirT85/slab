from packages.evaluation import report_card as rc
from packages.knowledge.retrieve import _fact_passages, lookup


def test_card_has_50_questions_with_real_sections_and_correct_lookups():
    titles = {p.title for p in _fact_passages()}
    assert len(rc.QUESTIONS) == 50
    for q, expected, _ in rc.QUESTIONS:
        for e in (expected if isinstance(expected, tuple) else (expected,)):
            assert e is None or e in titles, e


def test_grading_catches_made_up_numbers_loops_and_identity():
    ctx = "The base fee is 5,000 lamports."
    good = rc.grade("fees?", "Transaction fees", ["fee"], "The base fee is 5,000 lamports.", "Transaction fees", ctx)
    assert good.score == 5
    bad_num = rc.grade("fees?", "Transaction fees", ["fee"], "The fee is 3.5 million SOL.", "Transaction fees", ctx)
    assert bad_num.checks["grounded"] == 0
    looping = rc.grade("x", None, [], "Stay hydrated today. Stay hydrated today. Stay hydrated today.", None, "")
    assert looping.checks["fluent"] == 0
    other = rc.grade("who?", "Who SLAB is", ["slab"], "I am Open Assistant.", "Who SLAB is", "")
    assert other.checks["identity"] == 0 and other.checks["on_topic"] == 0


def test_answer_one_uses_live_guard_and_lookup():
    class Fake:
        def sample(self, prompt, **kw):
            assert "Context:" in prompt and kw["temperature"] == 0
            return type("R", (), {"text": " A wallet holds your keys.\nUser: x"})()
    text, title, ctx = rc.answer_one(Fake(), "what's a wallet?")
    assert text == "A wallet holds your keys." and title == "What a wallet is" and ctx
    text, title, _ = rc.answer_one(None, "SOL price today?")
    assert title == rc.LIVE and "live" in text


def test_list_markers_are_not_numbers_but_list_loops_are_loops():
    assert rc._numbers("1. a\n2. b") == set()
    assert rc.loops("1. lamports\n2. SOL\n3. SOL\n4. SOL\n5. lamports")


def test_autonomy_gate_blocks_worse_report_card(tmp_path, monkeypatch):
    import apps.autonomy as A
    from packages.evaluation import report_card
    scores = {"acc": 90.0, "cand": 85.0}
    monkeypatch.setattr(A, "ROOT", tmp_path)
    monkeypatch.setattr(report_card, "run", lambda p, device, out: {"score": scores["acc" if p.name == "acc" else "cand"]})
    ok, reason, card = A._report_card_gate(tmp_path / "acc", tmp_path / "c" / "r" / "cand")
    assert not ok and card == {"baseline": 90.0, "candidate": 85.0}
    scores["cand"] = 91.0
    assert A._report_card_gate(tmp_path / "acc", tmp_path / "c" / "r" / "cand")[0]


def test_half_written_candidate_is_not_resumable(tmp_path):
    import json
    import apps.autonomy as A
    step = tmp_path / "step_000400"
    step.mkdir()
    (tmp_path / "latest.json").write_text(json.dumps({"step": "step_000400", "path": str(step)}))
    (step / "model.safetensors").write_bytes(b"x")
    (step / "meta.json").write_text(json.dumps({"tokenizer_file": "tok.json"}))
    assert not A._resumable(tmp_path)
    (step / "tok.json").write_text("{}")
    assert A._resumable(tmp_path)


def test_chat_lessons_judged_on_new_material_with_small_slip_allowed():
    from apps.autonomy import _chat_decision
    cfg = {"promotion": {"min_improvement": 0.005, "max_forgetting_regression": 0.05}}
    v = lambda **k: {f"{n}:val": {"val_loss": x} for n, x in k.items()}
    base = v(chat_docs_qa=2.0, chat_casual=2.0, chat_slab=0.6, chat_oasst=2.80, tinystories=2.1)
    ok, _, _ = _chat_decision(base, v(chat_docs_qa=1.9, chat_casual=1.5, chat_slab=0.1, chat_oasst=2.84, tinystories=2.12), cfg)
    assert ok
    ok, why, _ = _chat_decision(base, v(chat_docs_qa=1.9, chat_casual=1.5, chat_slab=0.1, chat_oasst=2.90, tinystories=2.1), cfg)
    assert not ok and "chat_oasst" in why
    ok, why, _ = _chat_decision(base, v(chat_docs_qa=2.0, chat_casual=2.0, chat_slab=0.6, chat_oasst=2.8), cfg)
    assert not ok and "new material" in why
