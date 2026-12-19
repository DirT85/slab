import gzip
import json

from packages.datasets import chat_oasst


def _message(role, text, *, rank=None, quality=0.8, replies=None, **extra):
    row = {"message_id": text, "role": role, "lang": "en", "text": text,
           "review_result": True, "deleted": False, "synthetic": False,
           "labels": {"quality": {"value": quality}}, "replies": replies or []}
    if rank is not None:
        row["rank"] = rank
    row.update(extra)
    return row


def test_ranked_reviewed_tree_and_tree_split(tmp_path, monkeypatch):
    monkeypatch.setattr(chat_oasst, "DATA_DIR", tmp_path)
    monkeypatch.setattr(chat_oasst, "PROC_DIR", tmp_path / "processed" / "chat_oasst")
    manifests = []
    monkeypatch.setattr(chat_oasst, "update_registry", manifests.append)
    archive = tmp_path / "trees.gz"
    with gzip.open(archive, "wt", encoding="utf-8") as out:
        for i in range(30):
            bad = _message("assistant", "Toxic answer here.", rank=0, labels={"quality": {"value": 0.9}, "toxicity": {"value": 0.9}})
            lower = _message("assistant", "A second possible answer.", rank=2)
            follow = _message("prompter", "Please explain more details.")
            best = _message("assistant", "A good first answer.", rank=1,
                            replies=[follow])
            follow["replies"] = [_message("assistant", "Here are more details.", rank=0)]
            tree = {"message_tree_id": f"tree-{i}", "prompt": _message("prompter", "Tell me about tokens.", replies=[bad, lower, best])}
            out.write(json.dumps(tree) + "\n")
    manifest = chat_oasst.process(archive)
    assert manifest["kept_documents"] == 30
    assert manifests == [manifest]
    train, val = list(chat_oasst.iter_texts("train")), list(chat_oasst.iter_texts("val"))
    assert train and val and len(train) + len(val) == 30
    assert all(text == "User: Tell me about tokens.\nSLAB: A good first answer.\nUser: Please explain more details.\nSLAB: Here are more details.\n" for text in train + val)
    assert manifest["rejected"]["risk_label"] == 30


def test_rejects_unreviewed_and_non_english():
    assert chat_oasst.reject_reason(_message("assistant", "A reasonable answer.", review_result=False), "assistant")
    assert chat_oasst.reject_reason(_message("assistant", "Una respuesta buena.", lang="es"), "assistant")
    assert chat_oasst.reject_reason(_message("assistant", "A poor answer here.", quality=0.2), "assistant")
