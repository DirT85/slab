"""Editable devnet plan display settings. Nothing here creates a payment."""
from __future__ import annotations

import json
import threading
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool, model_validator
from solders.pubkey import Pubkey

from apps.api import admin

router = APIRouter(tags=["plans"])
CONFIG = Path.home() / ".config" / "slab"
_lock = threading.Lock()
DURATIONS = {"day": 86400, "month": 2592000, "forever": None}


class Plan(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    id: Literal["day", "month", "forever"]
    label: str = Field(min_length=1, max_length=48)
    sol: float = Field(strict=True, gt=0, le=100, allow_inf_nan=False)
    enabled: StrictBool = True


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    plans: list[Plan] = Field(min_length=3, max_length=3)

    @model_validator(mode="after")
    def unique(self):
        if {p.id for p in self.plans} != DURATIONS.keys():
            raise ValueError("One entry per plan is required")
        return self


def _public_key() -> str:
    # Solana's JSON array ends with 32 public bytes. Read backwards, unbuffered,
    # stopping at the separator before that half. Never load a signing key.
    tail = bytearray()
    with (CONFIG / "devnet-keypair.json").open("rb", buffering=0) as f:
        pos = f.seek(0, 2)
        separators = 0
        while pos and separators < 32:
            pos -= 1
            f.seek(pos)
            char = f.read(1)
            separators += char == b","
            tail.extend(char)
    if separators != 32:
        raise ValueError("Invalid devnet public key")
    values = json.loads(b"[" + tail[-2::-1])
    return str(Pubkey.from_bytes(bytes(values)))


def _save(data):
    path = CONFIG / "plans.json"
    with NamedTemporaryFile(mode="w", dir=CONFIG, delete=False) as f:
        json.dump(data, f, indent=2)
        f.write("\n")
    Path(f.name).replace(path)


def _load():
    path = CONFIG / "plans.json"
    if not path.exists():
        data = {"network": "devnet", "pay_to": _public_key(), "plans": [
            {"id": "day", "label": "24 hours", "sol": 0.05, "seconds": 86400},
            {"id": "month", "label": "30 days", "sol": 0.25, "seconds": 2592000},
            {"id": "forever", "label": "forever", "sol": 1.0, "seconds": None},
        ]}
        _save(data)
        return data
    data = json.loads(path.read_text())
    if data["network"] != "devnet":
        raise ValueError("Only devnet is supported")
    address = str(Pubkey.from_string(data["pay_to"]))
    plans = data["plans"]
    if any(p.pop("seconds") != DURATIONS[p["id"]] for p in plans):
        raise ValueError("Invalid duration")
    settings = Settings(plans=plans)
    return _config(address, settings)


def _config(address, settings):
    return {"network": "devnet", "pay_to": address,
            "plans": [dict(p.model_dump(), seconds=DURATIONS[p.id]) for p in settings.plans]}


def config(update: Settings | None = None):
    with _lock:
        try:
            data = _load()
            if update is not None:
                data = _config(data["pay_to"], update)
                _save(data)
            return data
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            raise HTTPException(503, "Devnet plans unavailable. Check the plan configuration.") from None


@router.get("/plans")
def public_plans(response: Response):
    response.headers["Cache-Control"] = "no-store"
    data = config()
    data["plans"] = [p for p in data["plans"] if p.get("enabled", True)]
    return data


@router.get("/admin/plans", dependencies=[Depends(admin.require)])
def admin_plans():
    return config()


@router.post("/admin/plans", dependencies=[Depends(admin.require)])
def update_plans(body: Settings):
    return config(body)
