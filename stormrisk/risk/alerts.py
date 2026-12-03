"""Telegram alerts for the spots on a person's route (optional).

Setup once:
 1. In Telegram, talk to @BotFather, send /newbot, copy the token.
 2. Windows PowerShell:  $env:TELEGRAM_BOT_TOKEN = "123456:ABC..."   (or put it in a .env you load yourself)
 3. Each person sends /start to your bot, then:  python -m stormrisk alerts --who   shows their chat ids.
 4. They subscribe in the web app (Alerts) with that chat id and the spots on their route.
Run  python -m stormrisk alerts  every 30 minutes during the season (Windows Task Scheduler or cron).
--dry-run prints the messages instead of sending them. A person is not warned twice about the same spot within
alerts.repeat_hours (default 6 h) unless its chance rises by 15 points or more.
"""
from __future__ import annotations

import json
import os
import pathlib
from datetime import datetime

import pandas as pd

from stormrisk import log
from stormrisk.download.common import get_json

API = "https://api.telegram.org/bot{token}/{method}"


def _token(cfg) -> str | None:
    return os.environ.get(cfg.get("alerts.telegram_token_env", "TELEGRAM_BOT_TOKEN"))


def who(cfg) -> None:
    tok = _token(cfg)
    if not tok:
        log.warn("set the TELEGRAM_BOT_TOKEN environment variable first")
        return
    data = get_json(API.format(token=tok, method="getUpdates"))
    seen = {}
    for u in data.get("result", []):
        m = u.get("message") or {}
        c = m.get("chat", {})
        if c.get("id"):
            seen[c["id"]] = c.get("first_name") or c.get("title") or ""
    for cid, name in seen.items():
        print(f"{cid}\t{name}")
    if not seen:
        print("nobody has messaged the bot yet: send it /start from Telegram, then run this again")


def _sent_log(cfg) -> tuple[pathlib.Path, dict]:
    p = cfg.out("alerts", "sent.json")
    return p, (json.loads(p.read_text(encoding="utf-8")) if p.exists() else {})


def _recently_sent(log_: dict, chat: str, sid: str, p: float, hours: float) -> bool:
    """Same spot, same person, within `hours`, and the chance has not jumped since: do not repeat."""
    last = log_.get(f"{chat}|{sid}")
    if not last:
        return False
    age_h = (datetime.now() - datetime.fromisoformat(last["time"])).total_seconds() / 3600
    return age_h < hours and p < last["p"] + 0.15


def build_messages(cfg) -> list[tuple[str, str, list]]:
    d = cfg.out("live", "x", mkdir=False).parent
    subs_p = cfg.out("alerts", "subscribers.json", mkdir=False)
    if not subs_p.exists():
        log.info("no alert subscribers yet (they subscribe in the web app)")
        return []
    subs = json.loads(subs_p.read_text(encoding="utf-8"))
    from stormrisk.risk.live import live_risk
    try:
        live_risk(cfg)
    except Exception as e:
        log.warn(f"live forecast failed ({e}); using the last saved result if it is recent")
    lp = d / "latest.json"
    if not lp.exists():
        log.warn("no live forecast result: nothing to alert on")
        return []
    made = datetime.fromisoformat(json.loads(lp.read_text(encoding="utf-8"))["generated_at"])
    max_age = float(cfg.get("alerts.max_forecast_age_minutes", 90))
    if (datetime.now() - made).total_seconds() / 60 > max_age:
        log.warn(f"the last forecast is from {made:%d %b %H:%M}, older than {max_age:.0f} min: no alerts sent")
        return []
    spots = pd.read_parquet(cfg.out("layers", "spots.parquet", mkdir=False))[["spot_id", "name"]]
    _, sent = _sent_log(cfg)
    repeat_h = float(cfg.get("alerts.repeat_hours", 6))
    msgs = []
    for sub in subs:
        worst = []
        for h in cfg.get("risk.horizons_h", [0, 1, 3, 6]):
            f = d / f"spots_h{h}.parquet"
            if not f.exists():
                continue
            r = pd.read_parquet(f)
            r = r[r.spot_id.isin(sub["spot_ids"]) & (r.p_water >= sub.get("min_probability", 0.5))]
            for x in r.itertuples():
                worst.append((h, x.spot_id, float(x.p_water)))
        if not worst:
            continue
        best = {}
        for h, sid, p in worst:
            if sid not in best or p > best[sid][1]:
                best[sid] = (h, p)
        best = {sid: v for sid, v in best.items() if not _recently_sent(sent, str(sub["chat_id"]), sid, v[1], repeat_h)}
        if not best:
            continue
        names = dict(zip(spots.spot_id, spots.name))
        lines = [f"- {names.get(sid, sid)}: {p:.0%} chance of waterlogging "
                 f"{'now' if h == 0 else f'within {h} h'}" for sid, (h, p) in sorted(best.items(), key=lambda kv: -kv[1][1])]
        text = (f"Storm alert for your route{' (' + sub['name'] + ')' if sub.get('name') else ''}:\n" + "\n".join(lines) +
                "\nForecast-based estimate. Plan another route if you can.")
        msgs.append((sub["chat_id"], text, [(sid, p) for sid, (_, p) in best.items()]))
    return msgs


def cli_alerts(cfg, args=None) -> None:
    if getattr(args, "who", False):
        who(cfg)
        return
    msgs = build_messages(cfg)
    tok = _token(cfg)
    dry = getattr(args, "dry_run", False) or not tok
    if not tok and not getattr(args, "dry_run", False):
        log.warn("TELEGRAM_BOT_TOKEN is not set: printing instead of sending")
    path, sent = _sent_log(cfg)
    for chat, text, items in msgs:
        if dry:
            print(f"--- to {chat}\n{text}\n")
            continue
        get_json(API.format(token=tok, method="sendMessage"), method="post", data={"chat_id": chat, "text": text})
        for sid, p in items:  # remember, so the next run (every 30 min) does not repeat the same warning
            sent[f"{chat}|{sid}"] = {"time": datetime.now().isoformat(timespec="minutes"), "p": round(p, 3)}
    if not dry:
        path.write_text(json.dumps(sent, indent=1), encoding="utf-8")
    log.info(f"{len(msgs)} alert(s) {'printed' if dry else 'sent'}")
