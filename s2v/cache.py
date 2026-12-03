"""Content-hash cache (data_contracts.md §4). `.cache/manifest.json` maps unit -> key -> outputs."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from .util import atomic_write_json, hash_obj, now_iso, read_json


class Manifest:
    def __init__(self, ws):
        self.ws = ws
        self.path: Path = ws.manifest_path
        self.data: dict[str, dict[str, Any]] = read_json(self.path) if self.path.exists() else {}

    @staticmethod
    def key(stage_version: str, inputs: Any) -> str:
        return hash_obj({"v": stage_version, "in": inputs})

    def fresh(self, unit: str, key: str) -> bool:
        e = self.data.get(unit)
        if not e or e.get("key") != key:
            return False
        return all(self.ws.p(o).exists() for o in e.get("outputs", []))

    def get(self, unit: str) -> dict | None:
        return self.data.get(unit)

    def put(self, unit: str, key: str, outputs: list[str], **extra) -> None:
        self.data[unit] = {"key": key, "outputs": outputs, "at": now_iso(), **extra}

    def drop(self, unit: str) -> None:
        self.data.pop(unit, None)

    def units(self, prefix: str) -> dict[str, dict]:
        return {k: v for k, v in self.data.items() if k.startswith(prefix)}

    def save(self) -> None:
        atomic_write_json(self.path, self.data)
