"""
Bake scored_graph.json for the Heat-Safe Route live browser router.
Scores every walking edge at 09:00, 14:00, 16:00 JST on 2025-08-01.
Run once; index.html reads the result directly.
"""
import json, datetime as dt
from pyproj import Transformer
from shapely.ops import unary_union
from shapely import STRtree

from route_shade import (sun_position, building_shadow,
                         parse_buildings, load_graph_metres,
                         TF, GML, GRAPH)

TF_INV = Transformer.from_crs(6677, 6668, always_xy=True)   # Tokyo metres -> lon/lat
JST    = dt.timezone(dt.timedelta(hours=9))
LAT, LON = 35.704, 139.836
DATE   = dt.date(2025, 8, 1)
HOURS  = [9, 14, 16]
OUT    = "scored_graph.json"


def main():
    print("Parsing buildings ...")
    blds = parse_buildings(GML)
    print(f"  {len(blds)} buildings")

    print("Loading graph ...")
    G, xy = load_graph_metres(GRAPH)
    print(f"  {G.number_of_nodes()} nodes, {G.number_of_edges()} edges")

    sun_meta = {}
    for hr in HOURS:
        when = dt.datetime(DATE.year, DATE.month, DATE.day, hr, 0, tzinfo=JST)
        elev, azim = sun_position(LAT, LON, when.astimezone(dt.timezone.utc))
        sun_meta[f"{hr:02d}:00"] = [round(elev, 1), round(azim, 1)]
        print(f"\nScoring edges at {hr:02d}:00 JST  (sun {elev:.1f}° / {azim:.1f}°) ...")
        shadows = [building_shadow(fp, h, elev, azim) for fp, h in blds]
        stree   = STRtree(shadows)
        for u, v, k, d in G.edges(keys=True, data=True):
            ln   = d["geom_m"]
            cand = stree.query(ln)
            shaded = 0.0
            if len(cand):
                shaded = ln.intersection(unary_union([shadows[i] for i in cand])).length
            d[f"shade_{hr:02d}"] = shaded / ln.length if ln.length else 0.0
        print(f"  done")

    print("\nBuilding JSON ...")

    # nodes
    nodes = []
    for n, d in G.nodes(data=True):
        lon, lat = TF_INV.transform(d["X"], d["Y"])
        nodes.append({"id": n, "lng": round(lon, 7), "lat": round(lat, 7)})

    # edges: keep best (shortest) parallel edge per directed (u,v) pair
    best = {}
    for u, v, k, d in G.edges(keys=True, data=True):
        key = (u, v)
        if key in best and d["length"] >= best[key]["length_m"]:
            continue
        geom = d["geom_m"]
        xs   = [c[0] for c in geom.coords]
        ys   = [c[1] for c in geom.coords]
        lons, lats = TF_INV.transform(xs, ys)
        best[key] = {
            "u": u, "v": v,
            "length_m": round(d["length"], 1),
            "shade_09": round(d["shade_09"], 4),
            "shade_14": round(d["shade_14"], 4),
            "shade_16": round(d["shade_16"], 4),
            "coords":   [[round(lo, 6), round(la, 6)] for lo, la in zip(lons, lats)],
        }
    edges = list(best.values())

    lngs = [n["lng"] for n in nodes]
    lats_ = [n["lat"] for n in nodes]
    meta = {
        "city":  "Koto-ku, Tokyo",
        "date":  "2025-08-01",
        "bbox":  [min(lngs), min(lats_), max(lngs), max(lats_)],
        "times": ["09:00", "14:00", "16:00"],
        "sun":   sun_meta,
        "walk_speed_m_per_min": 80,
        "alpha": {"fastest": 0, "balanced": 1.5, "coolest": 3.0},
        "origin": {"label": "Kameido Station", "lng": 139.82661, "lat": 35.69734},
    }

    out = {"meta": meta, "nodes": nodes, "edges": edges}
    raw = json.dumps(out, separators=(",", ":"))
    with open(OUT, "w") as f:
        f.write(raw)
    print(f"\nWrote {OUT}: {len(nodes)} nodes, {len(edges)} edges, {len(raw)//1024} KB")


if __name__ == "__main__":
    main()
