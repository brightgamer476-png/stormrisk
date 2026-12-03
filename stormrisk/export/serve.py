"""`python -m stormrisk serve`: the local web app (FastAPI API + the built React app).

Open http://127.0.0.1:8000 . The API is documented at http://127.0.0.1:8000/docs .
"""
from __future__ import annotations

import csv
import json
import threading
import uuid
from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd

from stormrisk import log
from stormrisk.config import ROOT
from stormrisk.export.web import sanitize

WEB_FILES = {"meta.json", "spots.geojson", "segments.geojson", "flowlines.geojson", "areas.geojson",
             "catchments.geojson", "drains.geojson", "lakes.geojson", "wards.geojson", "storms.json",
             "plan_sites.geojson", "pumps.geojson", "tree_teams.geojson", "pruning.json", "hillshade.png",
             "hillshade.json"}


class AppState:
    """Everything heavy is loaded once, on first use, and kept in memory."""

    def __init__(self, cfg):
        self.cfg = cfg
        self.web = cfg.out("web", "x", mkdir=False).parent
        self._lock = threading.Lock()
        self._engine = None
        self._engine_error = None
        self._rm = None
        self._rainmat = None
        self._plan = None
        self._trees = None
        self._segs = None
        self._sw = None
        self.live_fail = None  # time of the last failed forecast download
        self.live_error = None

    # ---- lazy members ----------------------------------------------------------------
    def engine(self):
        with self._lock:
            if self._engine is None and self._engine_error is None:
                try:
                    from stormrisk.risk.scenario import RiskEngine
                    self._engine = RiskEngine(self.cfg)
                except Exception as e:  # models or layers missing
                    self._engine_error = str(e)
                    log.warn(f"risk engine unavailable: {e}")
            return self._engine

    def rm(self):
        if self._rm is None:
            from stormrisk.hydro.network import RoutingModel
            self._rm = RoutingModel(self.cfg.out("runoff", "x", mkdir=False).parent)
        return self._rm

    def rainmat(self):
        if self._rainmat is None:
            from stormrisk.io.layers import read_layer
            from stormrisk.rain.storms import RainMatrix
            rain = read_layer(self.cfg, "rain_15min")
            self._rainmat = RainMatrix(rain, read_layer(self.cfg, "rain_availability"), sorted(rain.gauge_id.unique()))
        return self._rainmat

    def segweather(self):
        if self._sw is None:
            from stormrisk.features.segments import SegmentWeather
            self._sw = SegmentWeather(self.cfg)
        return self._sw

    def plan_inputs(self):
        if self._plan is None:
            from stormrisk.planner.pipeline import spot_capacity, spot_weights
            cand = gpd.read_parquet(self.cfg.out("planner", "candidates.parquet", mkdir=False))
            rm = self.rm()
            cap, src = spot_capacity(self.cfg, rm)
            down = [np.array(list(map(int, s.split())), dtype=int) for s in cand.down_spots]
            pts = cand.geometry.representative_point().to_crs(4326)
            self._plan = {"cand": cand, "cap": cap, "cap_src": src, "w": spot_weights(self.cfg, rm), "down": down,
                          "lon": pts.x.to_numpy(), "lat": pts.y.to_numpy()}
        return self._plan

    def trees(self):
        if self._trees is None:
            from stormrisk.io.layers import read_layer
            self._trees = read_layer(self.cfg, "trees")
        return self._trees

    def segments(self):
        """Road segments, their static tree features and their midpoints in lon/lat (a whole city: load once)."""
        if self._segs is None:
            from stormrisk.io.layers import read_layer
            seg = read_layer(self.cfg, "segments")
            mid = gpd.GeoSeries(seg.geometry.interpolate(0.5, normalized=True), crs=seg.crs).to_crs(4326)
            stp = self.cfg.out("features", "segments_static.parquet", mkdir=False)
            static = pd.read_parquet(stp).set_index("seg_id") if stp.exists() else None
            self._segs = {"seg": seg, "static": static, "mid": np.c_[mid.x.to_numpy(), mid.y.to_numpy()].round(6)}
        return self._segs


def create_app(cfg):
    from fastapi import Body, FastAPI, File, Form, HTTPException, UploadFile
    from fastapi.middleware.cors import CORSMiddleware
    from fastapi.middleware.gzip import GZipMiddleware
    from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
    from fastapi.staticfiles import StaticFiles

    st = AppState(cfg)
    app = FastAPI(title=cfg.title, version="0.1.0")
    app.add_middleware(GZipMiddleware, minimum_size=1000)
    app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
                       allow_methods=["*"], allow_headers=["*"])

    def J(obj, status: int = 200):
        return JSONResponse(sanitize(obj), status_code=status)

    def need(path: Path, what: str):
        if not path.exists():
            raise HTTPException(404, f"{what} is not built yet. Build the data first (steps in README.md).")

    # ---- static data ---------------------------------------------------------------------
    @app.get("/api/meta")
    def meta():
        p = st.web / "meta.json"
        need(p, "The web data")
        m = json.loads(p.read_text(encoding="utf-8"))
        lp = cfg.out("live", "latest.json", mkdir=False)
        m["live"] = json.loads(lp.read_text(encoding="utf-8")) if lp.exists() else None
        return J(m)

    @app.get("/api/data/{name}")
    def data(name: str):
        if name not in WEB_FILES:
            raise HTTPException(404, "unknown file")
        p = st.web / name
        need(p, name)
        media = "image/png" if name.endswith(".png") else "application/json"
        return FileResponse(p, media_type=media, headers={"Cache-Control": "no-cache"})

    # ---- risk -----------------------------------------------------------------------------
    def pack_risk(sp: pd.DataFrame, segs: pd.DataFrame) -> dict:
        spots = [{"spot_id": r.spot_id, "p": None if pd.isna(r.p_water) else round(float(r.p_water), 4),
                  "reasons": getattr(r, "top_reasons", None)} for r in sp.itertuples()]
        pw = np.round(segs.p_water.fillna(0).to_numpy() * 1000).astype(int)
        pt = np.round(segs.p_tree.fillna(0).to_numpy() * 1000).astype(int)
        pb = segs.p_blocked.fillna(0).to_numpy()
        top = segs.assign(i=np.arange(len(segs))).sort_values("p_blocked", ascending=False).head(150)
        mid = st.segments()["mid"]
        return {"spots": spots, "seg": {"pw": pw.tolist(), "pt": pt.tolist()},
                "summary": {"expected_flooded_spots": float(sp.p_water.fillna(0).sum()),
                            "expected_tree_falls": float(segs.p_tree.fillna(0).sum()),
                            "segments_blocked_50": int((pb >= 0.5).sum()), "segments_blocked_25": int((pb >= 0.25).sum())},
                # the app shows one row per road, so send enough stretches to find several different roads; `mid`
                # lets it fly to stretches the map file leaves out (a big city's side streets)
                "top_segments": [{"i": int(r.i), "road": r.road_name if isinstance(r.road_name, str) and r.road_name else None,
                                  "highway": r.highway if isinstance(r.highway, str) else None,
                                  "p": round(float(r.p_blocked), 3), "dominant": r.dominant,
                                  "mid": mid[int(r.i)].tolist()} for r in top.itertuples()]}

    @lru_cache(maxsize=64)
    def _scenario(total, peak, gust, ante5):
        eng = st.engine()
        if eng is None:
            raise HTTPException(503, f"Models are not trained yet ({st._engine_error}). Build the data first (steps in README.md).")
        r = eng.scenario(total, peak, gust, ante5)
        return pack_risk(r["spots"], r["segments"])

    @app.get("/api/risk/scenario")
    def scenario(rain_mm: float = 60, peak60_mm: float | None = None, gust_kmh: float = 50, ante5_mm: float = 20):
        rain_mm = float(np.clip(rain_mm, 1, 400))
        peak = None if peak60_mm is None else float(np.clip(peak60_mm, 1, rain_mm))
        out = dict(_scenario(round(rain_mm, 1), None if peak is None else round(peak, 1), round(float(gust_kmh), 0),
                             round(float(ante5_mm), 0)))
        out["inputs"] = {"rain_mm": rain_mm, "peak60_mm": peak, "gust_kmh": gust_kmh, "ante5_mm": ante5_mm}
        return J(out)

    @app.get("/api/live")
    def live(h: int = 0, refresh: bool = False):
        d = cfg.out("live", "x", mkdir=False).parent
        lp = d / "latest.json"
        fresh = False
        if lp.exists():
            info = json.loads(lp.read_text(encoding="utf-8"))
            age = datetime.now() - datetime.fromisoformat(info["generated_at"])
            fresh = age < timedelta(minutes=int(cfg.get("live.refresh_minutes", 30)))
        err = None
        # after a failed download, wait a few minutes before trying again so the app stays quick offline
        cooling = st.live_fail is not None and datetime.now() - st.live_fail < timedelta(minutes=5)
        if (refresh or not fresh) and not (cooling and not refresh):
            try:
                from stormrisk.risk.live import live_risk
                live_risk(cfg, tries=1, timeout=20, eng=st.engine())
                st.live_fail = None
            except Exception as e:
                st.live_fail = datetime.now()
                st.live_error = str(e)[:200]
                if not lp.exists():
                    raise HTTPException(503, f"Live forecast unavailable ({e}). Check the internet connection, "
                                             "or use the what-if storm.")
        if st.live_fail is not None:
            err = st.live_error
        info = json.loads(lp.read_text(encoding="utf-8"))
        age = datetime.now() - datetime.fromisoformat(info["generated_at"])
        info["stale"] = bool(err) or age > timedelta(minutes=int(cfg.get("live.refresh_minutes", 30)))
        info["refresh_error"] = err
        sp = d / f"spots_h{h}.parquet"
        if not sp.exists():
            raise HTTPException(404, f"no live result for +{h} h")
        out = pack_risk(pd.read_parquet(sp), pd.read_parquet(d / f"segments_h{h}.parquet"))
        out["live"] = info
        return J(out)

    # ---- spots and segments ------------------------------------------------------------------
    @app.get("/api/spots/{spot_id}")
    def spot(spot_id: str, storm_mm: float = 50):
        mdir = cfg.out("models", "waterlogging", "x", mkdir=False).parent
        rdir = cfg.out("runoff", "x", mkdir=False).parent
        out = {"spot_id": spot_id}
        hyd = pd.read_parquet(rdir / "spots_hydro.parquet").set_index("spot_id")
        if spot_id not in hyd.index:
            raise HTTPException(404, "unknown spot")
        out["hydro"] = hyd.loc[spot_id].drop(["local_cell", "drain_cell"], errors="ignore").to_dict()
        if (mdir / "spot_thresholds.parquet").exists():
            th = pd.read_parquet(mdir / "spot_thresholds.parquet").set_index("spot_id")
            out["threshold"] = th.loc[spot_id].to_dict() if spot_id in th.index else None
            cur = pd.read_parquet(mdir / "spot_threshold_curves.parquet")
            c = cur[cur.spot_id == spot_id].sort_values("peak60_mm")
            out["curve"] = {"x": c.peak60_mm.tolist(), "p": c.p.round(4).tolist()}
            rs = pd.read_parquet(mdir / "spot_reasons.parquet").set_index("spot_id")
            out["reasons"] = json.loads(rs.loc[spot_id, "reasons"]) if spot_id in rs.index else []
            out["reasons_based_on"] = rs.loc[spot_id, "based_on"] if spot_id in rs.index else None
        oof = cfg.report("waterlogging", "oof_predictions.parquet")
        sp = cfg.out("storms", "storms.parquet", mkdir=False)
        if oof.exists() and sp.exists():
            o = pd.read_parquet(oof)
            o = o[o.spot_id == spot_id].merge(pd.read_parquet(sp)[["storm_id", "start", "max_60min_mm"]], on="storm_id")
            o = o.sort_values("start", ascending=False)
            out["history"] = [{"storm_id": r.storm_id, "date": r.start.strftime("%Y-%m-%d %H:%M"), "flooded": int(r.y),
                               "weight": round(float(r.weight), 2), "p_model": round(float(r.p_lgbm), 3),
                               "gauge_peak60_mm": round(float(r.rule_score), 1), "city_peak60_mm": round(float(r.max_60min_mm), 1)}
                              for r in o.itertuples()]
        rm = st.rm()
        a2s = rm.area_to_spot(float(storm_mm))
        a2s = a2s[a2s.spot_id == spot_id].sort_values("volume_m3", ascending=False)
        i = int(np.flatnonzero(rm.spots.spot_id.to_numpy() == spot_id)[0])
        out["inflow"] = {"storm_mm": storm_mm, "local_m3": float(rm.inflow_design(storm_mm, "local")[i]),
                         "drain_m3": float(rm.inflow_design(storm_mm, "drain")[i]),
                         "areas": [{"area_id": int(r.area_id), "m3": round(float(r.volume_m3), 1)} for r in a2s.head(400).itertuples()]}
        return J(out)

    @app.get("/api/segments/{i}")
    def segment(i: int):
        S = st.segments()
        seg = S["seg"]
        if i < 0 or i >= len(seg):
            raise HTTPException(404, "unknown segment")
        row = seg.iloc[i]
        out = {"i": i, "seg_id": row.seg_id, "road": row.road_name, "highway": row.highway,
               "width_m": float(row.road_width_m), "length_m": float(row.length_m), "mid": S["mid"][i].tolist()}
        s = S["static"]
        if s is not None and row.seg_id in s.index:
            out["trees_summary"] = s.loc[row.seg_id].to_dict()
        trees = st.trees()
        if trees is not None:
            idx = trees.sindex.query(row.geometry.buffer(float(cfg.get("treefall.tree_buffer_m", 15))))
            t = trees.iloc[idx].sort_values("girth_cm", ascending=False).head(12)
            out["trees"] = [{"tree_id": r.tree_id, "species": r.species, "girth_cm": r.girth_cm, "height_m": r.height_m,
                             "health": r.health, "prone": int(r.prone)} for r in t.itertuples()]
        return J(out)

    # ---- storm replay -------------------------------------------------------------------------
    @app.get("/api/storms/{storm_id}")
    def storm(storm_id: str):
        sp = cfg.out("storms", "storms.parquet", mkdir=False)
        need(sp, "Storms")
        storms = pd.read_parquet(sp).set_index("storm_id")
        if storm_id not in storms.index:
            raise HTTPException(404, "unknown storm")
        s = storms.loc[storm_id]
        out = {"storm": {"storm_id": storm_id, **{k: (v.isoformat() if isinstance(v, pd.Timestamp) else v)
                                                  for k, v in s.drop(["s0", "s1"]).to_dict().items()}}}
        eng = st.engine()
        ss = pd.read_parquet(cfg.out("storms", "spot_storm.parquet", mkdir=False))
        ss = ss[ss.storm_id == storm_id]
        rows = ss[["spot_id"]].copy()
        if eng is not None and eng.wl is not None:
            f = ss.merge(eng.hyd, on="spot_id", how="left")
            rows["p_model"] = eng.wl.predict(f.reindex(columns=eng.wl_meta["features"]))
        lab = cfg.out("labels", "waterlogging_labels.parquet", mkdir=False)
        if lab.exists():
            lb = pd.read_parquet(lab)
            lb = lb[lb.storm_id == storm_id][["spot_id", "y", "weight"]]
            rows = rows.merge(lb, on="spot_id", how="left")
        oof = cfg.report("waterlogging", "oof_predictions.parquet")
        if oof.exists():
            o = pd.read_parquet(oof)
            rows = rows.merge(o[o.storm_id == storm_id][["spot_id", "p_lgbm"]].rename(columns={"p_lgbm": "p_test"}),
                              on="spot_id", how="left")
        out["spots"] = rows.to_dict("records")
        thr = float(cfg.get("waterlogging.probability_threshold", 0.5))
        if "y" in rows and "p_test" in rows:
            l = rows.dropna(subset=["y", "p_test"])
            out["summary"] = {"floods_reported": int((l.y == 1).sum()), "caught": int(((l.y == 1) & (l.p_test >= thr)).sum()),
                              "missed": int(((l.y == 1) & (l.p_test < thr)).sum()),
                              "false_alarms": int(((l.y == 0) & (l.p_test >= thr) & (l.weight >= 0.99)).sum())}
        # tree falls
        if eng is not None and eng.tf is not None:
            sw = st.segweather()
            pop = eng.static
            idx = np.array([sw.pos[x] for x in pop.seg_id], dtype=int)
            d = pd.concat([pop.reset_index(drop=True), sw.features(idx, storm_id)], axis=1)
            d["month"] = int(s.month)
            p = np.where(d.population, eng.tf.predict(d.reindex(columns=eng.tf_meta["features"])), 0.0)
            order = pd.Series(np.arange(len(eng.segments)), index=eng.segments.seg_id)
            pt = np.zeros(len(eng.segments))
            pt[order.loc[pop.seg_id].to_numpy()] = p
            out["seg"] = {"pt": np.round(pt * 1000).astype(int).tolist()}
            tfp = cfg.out("labels", "treefall_positives.parquet", mkdir=False)
            if tfp.exists():
                tp = pd.read_parquet(tfp)
                fell = tp[tp.storm_id == storm_id].seg_id
                out["seg"]["fell"] = order.reindex(fell).dropna().astype(int).tolist()
                out["seg"]["fell_mid"] = st.segments()["mid"][out["seg"]["fell"]].tolist()
            out["seg"]["expected_falls"] = float(pt.sum())
            out["seg"]["gust_max_kmh"] = float(np.nanmax(d.gust_max_kmh)) if d.gust_max_kmh.notna().any() else None
        # rain at the gauges
        try:
            rmx = st.rainmat()
            a, b = rmx.slot(s.start) - 4, rmx.slot(s.end) + 4
            blk = rmx.R[:, max(0, a):b].astype(float)
            out["rain"] = {"start": (s.start - pd.Timedelta(hours=1)).isoformat(), "step_min": 15,
                           "mean": np.round(blk.mean(axis=0), 2).tolist(), "max": np.round(blk.max(axis=0), 2).tolist()}
        except Exception as e:  # rainfall layer missing
            log.warn(f"replay rain unavailable: {e}")
        return J(out)

    # ---- runoff ---------------------------------------------------------------------------------
    @lru_cache(maxsize=16)
    def _area_runoff(P: float):
        a = st.rm().area_runoff(P)
        return [{"area_id": int(r.area_id), "mm": round(float(r.runoff_mm), 2), "m3": round(float(r.runoff_m3), 1)}
                for r in a.itertuples()]

    @app.get("/api/runoff")
    def runoff(storm_mm: float = 50):
        P = float(np.clip(storm_mm, 1, 400))
        rm = st.rm()
        inflow = rm.inflow_design(P, "drain")
        return J({"storm_mm": P, "areas": _area_runoff(round(P, 1)),
                  "spots": [{"spot_id": s, "m3": round(float(v), 1)} for s, v in zip(rm.spots.spot_id, inflow)]})

    # ---- rain-capture planner ---------------------------------------------------------------------
    @app.get("/api/plan")
    def plan(budget_lakh: float = 500, storm_mm: float = 75):
        from stormrisk.planner.pipeline import _select, captured
        need(cfg.out("planner", "candidates.parquet", mkdir=False), "The rain-capture plan")
        pi = st.plan_inputs()
        rm = st.rm()
        P = float(np.clip(storm_mm, 5, 300))
        cand = pi["cand"]
        inflow = rm.inflow_design(P, "drain")
        vols = captured(cand, P)
        obj = str(cfg.get("planner.objective", "excess_share"))
        if obj != "total" and np.maximum(inflow - pi["cap"], 0).sum() <= 0:
            obj = "total"
        sel, gains, red = _select(cand, vols, pi["down"], inflow, pi["cap"], pi["w"], budget_lakh * 1e5, obj,
                                  float(cfg.get("planner.groundwater_bonus", 0.3)))
        after = np.maximum(inflow - red, 0)
        eb, ea = np.maximum(inflow - pi["cap"], 0), np.maximum(after - pi["cap"], 0)
        sites = [{"cand_id": cand.cand_id.iloc[i], "rank": k + 1, "type": cand.site_type.iloc[i],
                  "name": cand["name"].iloc[i] if isinstance(cand["name"].iloc[i], str) else None,
                  "kind": cand["kind"].iloc[i],
                  "area_m2": float(cand.area_m2.iloc[i]), "cost_inr": float(cand.cost_inr.iloc[i]),
                  "captured_m3": float(vols[i]), "n_down_spots": int(cand.n_down_spots.iloc[i]),
                  "lon": float(pi["lon"][i]), "lat": float(pi["lat"][i])} for k, i in enumerate(sel)]
        spots = pd.DataFrame({"spot_id": rm.spots.spot_id, "before": inflow, "after": after, "capacity": pi["cap"],
                              "excess_before": eb, "excess_after": ea, "weight": pi["w"]})
        spots["cut_pct"] = np.where(spots.before > 0, 100 * (1 - spots.after / spots.before), 0)
        top = spots.sort_values(["weight", "excess_before"], ascending=False).head(15)
        has = eb > 0
        return J({"storm_mm": P, "budget_inr": budget_lakh * 1e5, "objective": obj, "capacity_from": pi["cap_src"],
                  "sites": sites, "spent_inr": float(sum(s["cost_inr"] for s in sites)),
                  "captured_m3": float(sum(s["captured_m3"] for s in sites)),
                  "spots_with_excess": int(has.sum()), "spots_fixed": int((has & (ea <= 1e-6)).sum()),
                  "mean_excess_removed_pct": float(100 * np.mean(1 - ea[has] / eb[has])) if has.any() else 0.0,
                  "top_spots": top.to_dict("records"), "n_candidates": int(len(cand))})

    @app.post("/api/plan/whatif")
    def whatif(payload: dict = Body(...)):
        from stormrisk.planner.pipeline import captured
        pi = st.plan_inputs()
        rm = st.rm()
        P = float(payload.get("storm_mm", 75))
        ids = set(payload.get("site_ids", []))
        cand = pi["cand"]
        sel = np.flatnonzero(cand.cand_id.isin(ids).to_numpy())
        vols = captured(cand.iloc[sel], P) if len(sel) else np.array([])
        inflow = rm.inflow_design(P, "drain")
        red = np.zeros(len(inflow))
        for v, i in zip(vols, sel):
            red[pi["down"][i]] += v
        after = np.maximum(inflow - red, 0)
        return J({"storm_mm": P, "spots": [{"spot_id": s, "before": float(b), "after": float(a)}
                                            for s, b, a in zip(rm.spots.spot_id, inflow, after)],
                  "captured_m3": float(vols.sum()) if len(vols) else 0.0})

    # ---- crews ---------------------------------------------------------------------------------------
    @app.get("/api/crews")
    def crews(pumps: int = 6, teams: int = 6, rain_mm: float = 50, gust_kmh: float = 70):
        from stormrisk.risk.crews import plan_crews, pruning_list
        eng = st.engine()
        if eng is None:
            raise HTTPException(503, "Models are not trained yet. Build the data first (steps in README.md).")
        r = eng.scenario(float(rain_mm), None, float(gust_kmh), 30.0)
        plan_ = plan_crews(cfg, r["spots"], r["segments"], int(np.clip(pumps, 0, 50)), int(np.clip(teams, 0, 50)))
        radius = float(cfg.get("crews.radius_km", 3.0)) * 1000 / float(cfg.get("crews.detour_factor", 1.3))
        out = {"radius_m": radius}
        for k, v in plan_.items():
            g = v["sites"].to_crs(4326)
            out[k] = {"covered_share": v["covered_share"], "expected_total": v["expected_total"],
                      "sites": [{"name": r_.name, "kind": r_.kind, "rank": int(r_.rank), "covered": float(r_.covered_risk),
                                 "lon": float(r_.geometry.x), "lat": float(r_.geometry.y)} for r_ in g.itertuples()]}
        out["pruning"] = pruning_list(cfg, r["segments"], 50).to_dict("records")
        return J(out)

    # ---- citizen reports -------------------------------------------------------------------------------
    rep_dir = cfg.out("citizen", "x").parent
    rep_csv = rep_dir / "reports.csv"
    fields = ["id", "time", "kind", "lat", "lon", "note", "photo"]

    @app.get("/api/reports")
    def reports():
        feats = []
        if rep_csv.exists():
            with open(rep_csv, encoding="utf-8") as f:
                for r in csv.DictReader(f):
                    feats.append({"type": "Feature", "properties": {k: r[k] for k in ("id", "time", "kind", "note", "photo")},
                                  "geometry": {"type": "Point", "coordinates": [float(r["lon"]), float(r["lat"])]}})
        return J({"type": "FeatureCollection", "features": feats[-500:]})

    @app.post("/api/reports")
    async def add_report(kind: str = Form(...), lat: float = Form(...), lon: float = Form(...), note: str = Form(""),
                         photo: UploadFile | None = File(None)):
        if kind not in ("water", "tree"):
            raise HTTPException(400, "kind must be 'water' or 'tree'")
        b = cfg.bbox
        if not (b[0] - 0.3 <= lon <= b[2] + 0.3 and b[1] - 0.3 <= lat <= b[3] + 0.3):
            raise HTTPException(400, "That location is outside the city.")
        rid = uuid.uuid4().hex[:10]
        fname = ""
        if photo is not None and photo.filename:
            if not (photo.content_type or "").startswith("image/"):
                raise HTTPException(400, "The photo must be an image.")
            data = await photo.read()
            if len(data) > 8 * 1024 * 1024:
                raise HTTPException(400, "The photo is larger than 8 MB.")
            ext = Path(photo.filename).suffix.lower()[:5] or ".jpg"
            (rep_dir / "photos").mkdir(parents=True, exist_ok=True)
            fname = f"{rid}{ext}"
            (rep_dir / "photos" / fname).write_bytes(data)
        new = not rep_csv.exists()
        with open(rep_csv, "a", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=fields)
            if new:
                w.writeheader()
            w.writerow({"id": rid, "time": datetime.now().isoformat(timespec="minutes"), "kind": kind,
                        "lat": round(lat, 6), "lon": round(lon, 6), "note": note[:500], "photo": fname})
        return J({"ok": True, "id": rid})

    @app.get("/api/reports/photo/{name}")
    def report_photo(name: str):
        p = rep_dir / "photos" / Path(name).name
        need(p, "Photo")
        return FileResponse(p)

    # ---- alerts ------------------------------------------------------------------------------------------
    @app.post("/api/alerts/subscribe")
    def subscribe(payload: dict = Body(...)):
        chat = str(payload.get("chat_id", "")).strip()
        spots = [str(s) for s in payload.get("spot_ids", [])][:50]
        if not chat.lstrip("-").isdigit():
            raise HTTPException(400, "The Telegram chat id is a number, e.g. 123456789.")
        if not spots:
            raise HTTPException(400, "Choose at least one spot on your route.")
        p = cfg.out("alerts", "subscribers.json")
        subs = json.loads(p.read_text(encoding="utf-8")) if p.exists() else []
        subs = [s for s in subs if s["chat_id"] != chat]
        subs.append({"chat_id": chat, "name": str(payload.get("name", ""))[:60], "spot_ids": spots,
                     "min_probability": float(payload.get("min_probability", cfg.get("alerts.min_probability", 0.5))),
                     "created": datetime.now().isoformat(timespec="minutes")})
        p.write_text(json.dumps(subs, indent=1), encoding="utf-8")
        return J({"ok": True, "subscribers": len(subs)})

    # ---- the web app ---------------------------------------------------------------------------------------
    dist = ROOT / "web" / "dist"
    if dist.exists():
        app.mount("/", StaticFiles(directory=dist, html=True), name="web")
    else:
        @app.get("/")
        def home():
            return HTMLResponse("<h1>API is running</h1><p>The web app is not built. In the <code>web</code> folder run "
                                "<code>npm install</code> then <code>npm run build</code>, or open "
                                "<a href='/docs'>/docs</a> for the API.</p>")
    return app


def cli_serve(cfg, args=None) -> None:
    import uvicorn
    host = getattr(args, "host", None) or cfg.get("web.host", "127.0.0.1")
    port = int(getattr(args, "port", None) or cfg.get("web.port", 8000))
    if not cfg.out("web", "meta.json", mkdir=False).exists():
        log.warn("web data not exported yet: run  python -m stormrisk export  (or all)")
    log.info(f"open http://{host}:{port}  (API docs at /docs). Ctrl+C to stop.")
    uvicorn.run(create_app(cfg), host=host, port=port, log_level="warning")
