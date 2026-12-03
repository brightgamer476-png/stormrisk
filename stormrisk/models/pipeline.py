"""Steps `train` and `evaluate`."""
from __future__ import annotations

from stormrisk import log


def cli_train(cfg, args=None) -> None:
    which = getattr(args, "model", "all") or "all"
    if which in ("all", "waterlogging"):
        log.step("train: waterlogging (Module 1)")
        from stormrisk.models.waterlogging import train as tw
        try:
            tw(cfg)
        except FileNotFoundError as e:
            log.warn(str(e))
    if which in ("all", "treefall"):
        log.step("train: tree falls (Module 3)")
        from stormrisk.models.treefall import train as tt
        try:
            tt(cfg)
        except FileNotFoundError as e:
            log.warn(str(e))


def cli_evaluate(cfg, args=None) -> None:
    from stormrisk.models.report import write_report
    write_report(cfg)
