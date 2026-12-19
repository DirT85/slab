"""Learning objectives: named, validated, self-describing data sources + hold-out split naming.

An objective declares the train dataset, the eval split used to measure the new
skill, and one or more "forgetting" splits whose regression bounds matter. The M2
first objective is Solana protocol docs (already built and registered).
"""
from __future__ import annotations

from pathlib import Path

from packages.common import DATA_DIR


class Objective:
    def __init__(self, id: str, name: str, train: str, eval: str,
                 forgetting: list[str], description: str = "",
                 mix: dict[str, float] | None = None,
                 eval_extra: list[str] | None = None):
        self.id = id
        self.name = name
        self.train = train          # dataset split id for training (mix)
        self.eval = eval            # split id whose val loss is the objective metric
        self.forgetting = forgetting  # split ids that must not regress
        self.description = description
        self.mix = mix or {train: 1.0}  # sampling weight per dataset in the train mix
        self.eval_extra = eval_extra or []  # additional held-out objective datasets

    def to_dict(self) -> dict:
        return {
            "id": self.id, "name": self.name, "train": self.train,
            "eval": self.eval, "forgetting": self.forgetting,
            "description": self.description, "mix": self.mix, "eval_extra": self.eval_extra,
        }


OBJECTIVES = {
    "solana-docs": Objective(
        id="solana-docs",
        name="Solana protocol & validator docs",
        train="solana_docs",
        eval="solana_docs",
        forgetting=["tinystories"],
        description="Learn Anza's Solana validator/protocol documentation (Apache-2.0).",
        mix={"solana_docs": 1.0, "tinystories": 0.25},  # replay share limits forgetting
    ),
    "solana-dev": Objective(
        id="solana-dev",
        name="Solana developer knowledge",
        train="anchor_docs",
        eval="anchor_docs",
        eval_extra=["program_examples", "spl_token_docs", "solana_dev_guides"],
        forgetting=["solana_docs", "tinystories"],
        description="Learn Anchor documentation and program example explanations, with replay of prior books.",
        mix={"anchor_docs": 1.0, "program_examples": 1.0,
             "spl_token_docs": 0.5, "solana_dev_guides": 0.5,
             "solana_docs": 0.5, "tinystories": 0.5},
    ),
    "chat": Objective(
        id="chat",
        name="Conversational instruction following",
        train="chat_oasst",
        eval="chat_oasst",
        eval_extra=["chat_dolly", "chat_oasst1", "chat_slab", "chat_docs_qa", "chat_math", "chat_casual"],
        forgetting=["tinystories", "solana_docs"],
        description="Answer-only SFT, mostly on NEW material (grounded Wikipedia/docs Q&A, slang chats, SLAB facts); "
                    "the old chat sets are already memorised, so they get a small share to hold the skill.",
        mix={"chat_oasst": 0.3, "chat_dolly": 0.25, "chat_oasst1": 0.2, "chat_slab": 0.15,
             "chat_docs_qa": 1.0, "chat_math": 0.1, "chat_casual": 0.15,
             "tinystories": 0.02, "solana_docs": 0.02},
    ),
}


def resolve_objective(obj_id: str) -> Objective:
    if obj_id not in OBJECTIVES:
        raise KeyError(f"unknown objective {obj_id!r}; have {list(OBJECTIVES)}")
    return OBJECTIVES[obj_id]


def get_objective(obj_id: str | None) -> Objective | None:
    return resolve_objective(obj_id) if obj_id else None


def next_unconverged_objective(converged: set[str], priority: list[str] | None = None) -> tuple[Objective | None, str]:
    """First objective in registration order that is unconverged and data-ready.

    Returns (objective, reason). reason is "converged" / "not-ready" / "none"
    describing why the loop should skip or idle. A not-ready objective (e.g.
    solana-dev mid-build) is skipped and logged, not treated as a crash.
    """
    order = [OBJECTIVES[i] for i in (priority or []) if i in OBJECTIVES]
    order += [o for o in OBJECTIVES.values() if o not in order]
    for obj in order:
        if obj.id in converged:
            continue
        ok, problems = objective_ready(obj)
        if not ok:
            return None, f"objective {obj.id} not ready: {problems}"
        return obj, ""
    return None, "all objectives converged"


def resolve_train_datasets(obj: Objective | None) -> list[str]:
    """Training mix: the objective dataset + every forgetting dataset (replay) so prior skills stay sharp."""
    if obj is None:
        return ["tinystories"]
    return list(dict.fromkeys([obj.train, *obj.mix, *obj.forgetting]))


def mix_weights(obj: Objective | None, datasets: list[str]) -> list[float]:
    """Per-dataset sampling weights for the train mix (normalised later by the trainer)."""
    if obj is None:
        return [1.0] * len(datasets)
    return [obj.mix.get(d, 1.0) for d in datasets]


def resolve_eval_splits(eval_splits_arg: str | None, obj: Objective | None) -> list[tuple[str, str]]:
    """Eval specs as [(dataset, split), ...]. The objective metric is dataset:val; forgetting checks are forgetting:val."""
    if eval_splits_arg:
        return [tuple(s.split(":", 1)) for s in eval_splits_arg.split(",")]
    if obj is None:
        return [("tinystories", "val")]
    return [(ds, "val") for ds in dict.fromkeys([obj.eval, *obj.eval_extra, *obj.forgetting])]


def split_path(dataset: str, split: str) -> Path:
    """Map a logical dataset id + split to its built jsonl (or the token cache is derived later)."""
    return DATA_DIR / "processed" / dataset / f"{split}.jsonl"


def objective_ready(obj: Objective) -> tuple[bool, str]:
    problems = []
    for ds in resolve_train_datasets(obj):
        p = split_path(ds, "train")
        if not p.exists():
            problems.append(f"missing {p}")
    for ds, split in resolve_eval_splits(None, obj):
        p = split_path(ds, split)
        if not p.exists():
            problems.append(f"missing {p}")
    return (not problems, "; ".join(problems))
