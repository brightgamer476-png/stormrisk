"""Load config/config.yaml and resolve every path for the current mode (demo or real)."""
from __future__ import annotations

import copy
import os
from pathlib import Path
from typing import Any

import pandas as pd
import yaml

ROOT = Path(__file__).resolve().parents[1]
CONFIG_DIR = ROOT / "config"


def _deep_update(base: dict, extra: dict) -> dict:
    for k, v in extra.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            _deep_update(base[k], v)
        else:
            base[k] = v
    return base


class Config:
    """Thin wrapper around the YAML dict with helpers for paths and lookup tables.

    cfg["terrain"]["resolution_m"]      -> plain dict access
    cfg.get("terrain.resolution_m", 30) -> dotted access with default
    cfg.raw_dir / cfg.processed_dir     -> mode-aware folders
    """

    def __init__(self, data: dict, root: Path = ROOT):
        self.data = data
        self.root = root

    # ---- dict-like -------------------------------------------------------
    def __getitem__(self, key: str) -> Any:
        return self.data[key]

    def get(self, dotted: str, default: Any = None) -> Any:
        cur: Any = self.data
        for part in dotted.split("."):
            if not isinstance(cur, dict) or part not in cur:
                return default
            cur = cur[part]
        return cur

    # ---- mode & area -------------------------------------------------------
    @property
    def mode(self) -> str:
        return str(self.data["project"].get("mode", "demo")).lower()

    @property
    def title(self) -> str:
        return str(self.data["project"].get("title", "Storm Risk"))

    @property
    def is_demo(self) -> bool:
        return self.mode == "demo"

    @property
    def bbox(self) -> list[float]:
        return list(self.data["area"][self.mode]["bbox"])

    @property
    def crs(self) -> str:
        return self.data["area"]["crs"]

    # ---- folders -------------------------------------------------------------
    def _p(self, rel: str) -> Path:
        p = Path(rel)
        return p if p.is_absolute() else self.root / p

    @property
    def raw_dir(self) -> Path:
        return self._p(self.data["paths"]["demo_raw"] if self.is_demo else self.data["paths"]["raw"])

    @property
    def truth_dir(self) -> Path:
        return self._p(self.data["paths"]["demo_truth"])

    @property
    def processed_dir(self) -> Path:
        return self._p(self.data["paths"]["processed"]) / self.mode

    @property
    def reports_dir(self) -> Path:
        return self._p(self.data["paths"]["reports"]) / self.mode

    @property
    def cache_dir(self) -> Path:
        return self._p(self.data["paths"]["cache"])

    def raw(self, layer: str) -> Path:
        return self.raw_dir / layer

    def out(self, *parts: str, mkdir: bool = True) -> Path:
        """Path inside data/processed/<mode>/ ; parent folders are created."""
        p = self.processed_dir.joinpath(*parts)
        if mkdir:
            p.parent.mkdir(parents=True, exist_ok=True)
        return p

    def report(self, *parts: str) -> Path:
        p = self.reports_dir.joinpath(*parts)
        p.parent.mkdir(parents=True, exist_ok=True)
        return p

    # ---- lookup tables -----------------------------------------------------
    def table(self, name: str) -> pd.DataFrame:
        return pd.read_csv(CONFIG_DIR / name, comment="#", skipinitialspace=True)

    def aliases(self) -> dict:
        with open(CONFIG_DIR / "column_aliases.yaml", encoding="utf-8") as f:
            return yaml.safe_load(f)

    def opencity_sources(self) -> dict:
        with open(CONFIG_DIR / "opencity_sources.yaml", encoding="utf-8") as f:
            return yaml.safe_load(f)

    def copy_with(self, **overrides) -> "Config":
        d = copy.deepcopy(self.data)
        _deep_update(d, overrides)
        return Config(d, self.root)


def load_config(path: str | os.PathLike | None = None, mode: str | None = None) -> Config:
    path = Path(path) if path else CONFIG_DIR / "config.yaml"
    with open(path, encoding="utf-8") as f:
        data = yaml.safe_load(f)
    local = path.with_name("config.local.yaml")  # optional personal overrides, not shipped
    if local.exists():
        with open(local, encoding="utf-8") as f:
            _deep_update(data, yaml.safe_load(f) or {})
    env_mode = os.environ.get("STORMRISK_MODE")
    if mode or env_mode:
        data["project"]["mode"] = (mode or env_mode).lower()
    if data["project"]["mode"] not in ("demo", "real"):
        raise ValueError("project.mode must be 'demo' or 'real'")
    return Config(data, ROOT)
