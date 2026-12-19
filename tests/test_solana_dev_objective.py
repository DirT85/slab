from packages.autonomy.objectives import (mix_weights, resolve_eval_splits,
                                          resolve_objective, resolve_train_datasets)
from packages.autonomy.config import DEFAULTS


def test_second_objective_mix_and_holdouts():
    assert DEFAULTS["objective_priority"] == ["solana-docs", "solana-dev", "chat"]
    obj = resolve_objective("solana-dev")
    datasets = resolve_train_datasets(obj)
    assert datasets == ["anchor_docs", "program_examples", "spl_token_docs", "solana_dev_guides", "solana_docs", "tinystories"]
    assert mix_weights(obj, datasets) == [1.0, 1.0, 0.5, 0.5, 0.5, 0.5]
    assert resolve_eval_splits(None, obj) == [
        ("anchor_docs", "val"), ("program_examples", "val"), ("spl_token_docs", "val"), ("solana_dev_guides", "val"),
        ("solana_docs", "val"), ("tinystories", "val")]


def test_chat_objective_sft_mix_with_small_replay():
    obj = resolve_objective("chat")
    datasets = resolve_train_datasets(obj)
    assert datasets == ["chat_oasst", "chat_dolly", "chat_oasst1", "chat_slab", "chat_docs_qa", "chat_math", "chat_casual", "tinystories", "solana_docs"]
    assert mix_weights(obj, datasets) == [0.3, 0.25, 0.2, 0.15, 1.0, 0.1, 0.15, 0.02, 0.02]
    assert resolve_eval_splits(None, obj) == [(name, "val") for name in datasets]
