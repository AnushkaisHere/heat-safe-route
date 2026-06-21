"""
Multi-stop heat-safe itinerary optimizer  —  walk-only MVP (start + 2 stops).

This sits ON TOP of the single-leg shade engine in route_shade.py. It does NOT
reimplement the engine — it imports it:

    sun_position, building_shadow, parse_buildings, load_graph_metres, TF, GML, GRAPH

What this adds (the new layer):
  1. score_all_edges(...)  - run the shadow + shade-fraction + cool_cost pass ONCE
                             over the whole graph (the expensive step), so every
                             leg is just two cheap shortest_path lookups.
  2. plan_leg(G, a, b)     - reusable per-leg planner: returns path, length,
                             shaded length, shade fraction, summed cool_cost.
  3. plan_itinerary(...)   - enumerate every visit order for a fixed start + the
                             destination stops (k! orders; k=2 -> 2 orders),
                             plan each leg coolest, sum the legs, pick the lowest.
  4. before/after report   - optimized order vs the as-entered order, with totals.

Run:  put this next to route_shade.py, with the same data on disk, then `python itinerary.py`.
Edit the CONFIG block below to move the stops.
"""
import itertools
import json
import datetime as dt
import numpy as np
import networkx as nx
from shapely.ops import unary_union
from shapely import STRtree
from pyproj import Transformer
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.patches import Patch

# Reuse the engine. (route_shade.main() is guarded by __main__, so importing is safe.)
from route_shade import (sun_position, building_shadow,
                         parse_buildings, load_graph_metres,
                         TF, GML, GRAPH)

# Inverse of the engine's transform: Tokyo metres (6677) -> lon/lat (6668 ~ WGS84),
# used to write GeoJSON / feed Cesium (both want degrees).
TF_INV = Transformer.from_crs(6677, 6668, always_xy=True)

# ======================================================================= CONFIG
ALPHA = 3.0                                   # sun penalty; same knob as the base engine
LAT, LON = 35.704, 139.836                    # reference point for the sun calc
JST = dt.timezone(dt.timedelta(hours=9))
WHEN = dt.datetime(2025, 8, 1, 14, 0, tzinfo=JST)

# Start + 2 destination stops, as (label, lon, lat).
# All chosen INSIDE the dense southern building coverage and within ~1-1.5 km of
# each other, so every leg is scored entirely on real building data.
#   coverage bbox:  S 35.6996  N 35.7084  W 139.8247  E 139.8503
# These are starting guesses — run once, look at the map, nudge to taste.
START = ("Start", 139.82916, 35.70006)
STOPS = [("B",     139.82595, 35.70066)]
# ==============================================================================


def score_all_edges(G, blds, elev, azim, alpha=ALPHA):
    """Run the shadow/shade-fraction/cool_cost pass ONCE over every edge.

    This is the expensive part (build all shadows, index them, intersect each
    edge). After this call every edge carries 'shade' and 'cool_cost', and any
    number of legs can be planned with cheap shortest_path lookups.

    NOTE: this is lifted verbatim from route_shade.main()'s scoring loop. The
    clean move is to hoist this same function INTO route_shade.py so both scripts
    share one definition; kept here so the optimizer is self-contained for now.
    """
    shadows = [building_shadow(fp, h, elev, azim) for fp, h in blds]
    stree = STRtree(shadows)
    for u, v, k, d in G.edges(keys=True, data=True):
        ln = d["geom_m"]
        cand = stree.query(ln)
        shaded = 0.0
        if len(cand):
            shade_here = unary_union([shadows[i] for i in cand])
            shaded = ln.intersection(shade_here).length
        frac = shaded / ln.length if ln.length else 0.0
        d["shade"] = frac
        d["cool_cost"] = d["length"] * (1 + alpha * (1 - frac))
    return shadows


def nearest_node(G, lon, lat):
    """Snap a (lon, lat) stop to the nearest graph node. Works in metres (6677),
    matching how load_graph_metres stored node 'X'/'Y'."""
    x, y = TF.transform(lon, lat)                       # lon/lat -> Tokyo metres
    nodes = list(G.nodes())
    X = np.array([G.nodes[n]["X"] for n in nodes])
    Y = np.array([G.nodes[n]["Y"] for n in nodes])
    i = int(np.argmin((X - x) ** 2 + (Y - y) ** 2))
    snap_dist = float(np.hypot(X[i] - x, Y[i] - y))
    return nodes[i], snap_dist


def leg_stats(G, path):
    """Summarise one leg's path: geometry segments, length, shaded length,
    shade fraction, and summed cool_cost. Mirrors route_shade's route_stats,
    but also returns the cool_cost sum so itineraries can be scored."""
    segs, length, shaded, cost = [], 0.0, 0.0, 0.0
    for a, b in zip(path[:-1], path[1:]):
        d = min(G.get_edge_data(a, b).values(), key=lambda e: e["length"])
        segs.append(d["geom_m"])
        length += d["length"]
        shaded += d["shade"] * d["length"]
        cost += d["cool_cost"]
    return {"path": path, "segs": segs, "length": length,
            "shaded": shaded, "shade_frac": shaded / length if length else 0.0,
            "cool_cost": cost}


def plan_leg(G, a, b, weight="cool_cost"):
    """Plan one leg a->b on the pre-scored graph. Default routes coolest.
    Returns a leg_stats dict, or None if the nodes aren't connected."""
    try:
        path = nx.shortest_path(G, a, b, weight=weight)
    except nx.NetworkXNoPath:
        return None
    return leg_stats(G, path)


def plan_itinerary(G, start_node, stop_nodes, weight="cool_cost"):
    """Enumerate every visit order for a FIXED start over the destination stops
    (k! orders; here k=2 -> 2 orders). Plan each leg using `weight`, sum the legs,
    return every order's result sorted by total_len (if weight='length') or
    total_cost (otherwise), best first."""
    results = []
    for order in itertools.permutations(range(len(stop_nodes))):
        seq = [start_node] + [stop_nodes[i] for i in order]
        legs = [plan_leg(G, x, y, weight=weight) for x, y in zip(seq[:-1], seq[1:])]
        if any(l is None for l in legs):           # some leg unreachable
            continue
        total_len = sum(l["length"] for l in legs)
        total_shaded = sum(l["shaded"] for l in legs)
        results.append({
            "order": order,                          # tuple of stop indices
            "legs": legs,
            "total_len": total_len,
            "total_shaded": total_shaded,
            "total_shade_frac": total_shaded / total_len if total_len else 0.0,
            "total_cost": sum(l["cool_cost"] for l in legs),
        })
    sort_key = "total_len" if weight == "length" else "total_cost"
    results.sort(key=lambda r: r[sort_key])
    return results


def order_label(order, stops):
    return "Start -> " + " -> ".join(stops[i][0] for i in order)


def _seg_lonlat(segs):
    """Concatenate a leg's metric segments into one lon/lat coordinate list,
    dropping the duplicated vertex where consecutive segments meet."""
    coords = []
    for seg in segs:
        xs = [c[0] for c in seg.coords]
        ys = [c[1] for c in seg.coords]
        lons, lats = TF_INV.transform(xs, ys)           # metres -> lon/lat
        for lon, lat in zip(lons, lats):
            pt = [round(lon, 7), round(lat, 7)]
            if not coords or coords[-1] != pt:          # de-dup join points
                coords.append(pt)
    return coords


def build_itinerary_geojson(G, seq_nodes, seq_labels, best, as_entered, short_legs, short_seq_labels, meta):
    """Build a GeoJSON FeatureCollection for the optimal itinerary:
       - one LineString feature per coolest leg  (kind='leg')
       - one LineString feature per shortest leg (kind='shortest_leg')
       - one Point feature per stop (numbered, labelled)
       plus a top-level 'metadata' block for the viewer (time, sun, totals)."""
    features = []
    for i, leg in enumerate(best["legs"]):
        features.append({
            "type": "Feature",
            "properties": {
                "kind": "leg", "index": i,
                "from": seq_labels[i], "to": seq_labels[i + 1],
                "length_m": round(leg["length"], 1),
                "shade_pct": round(leg["shade_frac"] * 100, 1),
            },
            "geometry": {"type": "LineString",
                         "coordinates": _seg_lonlat(leg["segs"])},
        })
    for i, leg in enumerate(short_legs):
        features.append({
            "type": "Feature",
            "properties": {
                "kind": "shortest_leg", "index": i,
                "from": short_seq_labels[i], "to": short_seq_labels[i + 1],
                "length_m": round(leg["length"], 1),
                "shade_pct": round(leg["shade_frac"] * 100, 1),
            },
            "geometry": {"type": "LineString",
                         "coordinates": _seg_lonlat(leg["segs"])},
        })
    for i, (n, lab) in enumerate(zip(seq_nodes, seq_labels)):
        lon, lat = TF_INV.transform(G.nodes[n]["X"], G.nodes[n]["Y"])
        features.append({
            "type": "Feature",
            "properties": {"kind": "stop", "index": i, "label": lab},
            "geometry": {"type": "Point",
                         "coordinates": [round(lon, 7), round(lat, 7)]},
        })
    short_total_len  = sum(l["length"]  for l in short_legs)
    short_total_shad = sum(l["shaded"]  for l in short_legs)
    short_shade_frac = short_total_shad / short_total_len if short_total_len else 0.0
    return {
        "type": "FeatureCollection",
        "metadata": {
            **meta,
            "order": seq_labels,
            "total_length_m": round(best["total_len"], 1),
            "total_shade_pct": round(best["total_shade_frac"] * 100, 1),
            "as_entered_length_m": round(as_entered["total_len"], 1),
            "as_entered_shade_pct": round(as_entered["total_shade_frac"] * 100, 1),
            "shortest_length_m": round(short_total_len, 1),
            "shortest_shade_pct": round(short_shade_frac * 100, 1),
        },
        "features": features,
    }


def write_geojson(path, gj):
    with open(path, "w") as f:
        json.dump(gj, f, indent=1)
    return path


# ===================================================================== main =====
def main():
    print("Parsing buildings ...")
    blds = parse_buildings(GML)
    foots = [fp for fp, _ in blds]
    print(f"  {len(blds)} buildings")

    print("Loading graph ...")
    G, xy = load_graph_metres(GRAPH)
    print(f"  {G.number_of_nodes()} nodes, {G.number_of_edges()} edges")

    elev, azim = sun_position(LAT, LON, WHEN.astimezone(dt.timezone.utc))
    print(f"\nTime {WHEN:%Y-%m-%d %H:%M} JST  ->  sun elevation {elev:.1f} deg, azimuth {azim:.1f} deg")

    print("Scoring all edges ONCE ...")
    shadows = score_all_edges(G, blds, elev, azim, ALPHA)

    # snap the stops
    start_node, sd0 = nearest_node(G, START[1], START[2])
    stop_nodes, snaps = [], [sd0]
    for lab, lo, la in STOPS:
        n, sd = nearest_node(G, lo, la)
        stop_nodes.append(n)
        snaps.append(sd)
    print("Snapping stops to graph nodes (snap distance in metres):")
    for (lab, _, _), sd in zip([START] + STOPS, snaps):
        flag = "  <-- far from any path; move it" if sd > 80 else ""
        print(f"  {lab:6} snapped {sd:5.0f} m{flag}")

    # enumerate + score — coolest itinerary
    results = plan_itinerary(G, start_node, stop_nodes, weight="cool_cost")
    if not results:
        print("\nNo order is fully connected on the walking graph — move the stops.")
        return

    # enumerate + score — shortest itinerary (best order AND per-leg routing by distance)
    short_results = plan_itinerary(G, start_node, stop_nodes, weight="length")

    best      = results[0]
    shortest  = short_results[0]
    as_entered = next(r for r in results
                      if r["order"] == tuple(range(len(stop_nodes))))

    # sequences for the optimal coolest order (defined once, reused throughout)
    seq_nodes  = [start_node] + [stop_nodes[i]  for i in best["order"]]
    seq_labels = ["Start"]    + [STOPS[i][0]     for i in best["order"]]

    short_legs       = shortest["legs"]
    short_total_len  = shortest["total_len"]
    short_shade_frac = shortest["total_shade_frac"]
    short_seq_labels = ["Start"] + [STOPS[i][0] for i in shortest["order"]]

    # ----------------------------------------------------------- before/after
    print("\n================ ITINERARY ORDER COMPARISON ================")
    print(f"{'order':22} | {'length':>8} | {'in shade':>9} | {'cost':>9}")
    print("-" * 60)
    for r in results:
        tag = "  *BEST*" if r is best else ""
        tag += "  (as entered)" if r is as_entered else ""
        print(f"{order_label(r['order'], STOPS):22} | {r['total_len']:>6.0f} m | "
              f"{r['total_shade_frac']*100:>7.0f} % | {r['total_cost']:>9.0f}{tag}")
    print("-" * 60)
    dlen = best["total_len"] - as_entered["total_len"]
    dshade = (best["total_shade_frac"] - as_entered["total_shade_frac"]) * 100
    if best is as_entered:
        print("As-entered order is already optimal (expected sometimes at 2 stops).")
    else:
        print(f"Optimal order vs as-entered: {dlen:+.0f} m length, "
              f"{dshade:+.1f} percentage-points shade.")

    # ------------------------------------------------ coolest vs shortest
    print("\n================ COOLEST vs SHORTEST COMPARISON ================")
    print(f"{'':12} | {'length':>8} | {'in shade':>9} | {'cost':>9}")
    print("-" * 55)
    print(f"{'shortest':12} | {short_total_len:>6.0f} m | {short_shade_frac*100:>7.0f} % | "
          f"{sum(l['cool_cost'] for l in short_legs):>9.0f}")
    print(f"{'coolest':12} | {best['total_len']:>6.0f} m | {best['total_shade_frac']*100:>7.0f} % | "
          f"{best['total_cost']:>9.0f}")
    print("-" * 55)
    dlen_cs   = best["total_len"] - short_total_len
    dshade_cs = (best["total_shade_frac"] - short_shade_frac) * 100
    print(f"Coolest is {dlen_cs:+.0f} m ({dlen_cs/short_total_len*100:+.1f}%) "
          f"but {dshade_cs:+.1f} pp more shaded")

    print("\nPer-leg breakdown (optimal order):")
    print(f"  {'leg':<13} | {'shortest':^24} | {'coolest':^24}")
    print(f"  {'-'*13}-+-{'-'*24}-+-{'-'*24}")
    for (a, b), leg, sleg in zip(zip(seq_labels[:-1], seq_labels[1:]),
                                 best["legs"], short_legs):
        print(f"  {a}->{b:<5} | {sleg['length']:5.0f} m  {sleg['shade_frac']*100:3.0f}% shade"
              f"        | {leg['length']:5.0f} m  {leg['shade_frac']*100:3.0f}% shade")

    # --------------------------------------------------------------- figure
    fig, ax = plt.subplots(figsize=(13, 9))
    sm = unary_union(shadows)
    for g in (sm.geoms if sm.geom_type.startswith("Multi") else [sm]):
        if g.geom_type == "Polygon":
            ax.fill(*g.exterior.xy, color="#3b6ea5", alpha=0.10, lw=0, zorder=1)
    for fp in foots:
        ax.fill(*fp.exterior.xy, color="#5a5a5a", lw=0, zorder=2)
    for u, v, k, d in G.edges(keys=True, data=True):
        x, y = d["geom_m"].xy
        ax.plot(x, y, color="#dddddd", lw=0.5, zorder=3)

    leg_colors = ["#1a9850", "#0571b0", "#7b3294", "#e6a817"]
    for li, leg in enumerate(best["legs"]):
        c = leg_colors[li % len(leg_colors)]
        for seg in leg["segs"]:
            x, y = seg.xy
            ax.plot(x, y, color=c, lw=4.5, zorder=4)
    for leg in short_legs:
        for seg in leg["segs"]:
            x, y = seg.xy
            ax.plot(x, y, color="#d73027", lw=2.0, zorder=5)
    # numbered stop markers
    for idx, (n, lab) in enumerate(zip(seq_nodes, seq_labels)):
        px, py = G.nodes[n]["X"], G.nodes[n]["Y"]
        ax.scatter(px, py, c="black", s=160, zorder=7)
        ax.annotate(f"{idx}:{lab}", (px, py), color="white", fontsize=8,
                    ha="center", va="center", zorder=8, weight="bold")

    handles = [Line2D([], [], color="#d73027", lw=2.5, linestyle="--",
                      label=f"shortest  {short_total_len:.0f} m, {short_shade_frac*100:.0f}% shade")]
    handles += [Line2D([], [], color=leg_colors[i % len(leg_colors)], lw=3.5,
                       label=f"coolest leg {i+1}: {seq_labels[i]}->{seq_labels[i+1]} "
                             f"({leg['shade_frac']*100:.0f}% shade)")
                for i, leg in enumerate(best["legs"])]
    handles += [Patch(color="#3b6ea5", alpha=0.10, label="building shadow"),
                Patch(color="#5a5a5a", label="building")]
    ax.legend(handles=handles, loc="upper left", fontsize=9, framealpha=0.9)
    ax.set_title(
        f"Coolest vs shortest itinerary — {order_label(best['order'], STOPS)} "
        f"— {WHEN:%H:%M} JST (sun {elev:.0f}/{azim:.0f})\n"
        f"coolest: {best['total_len']:.0f} m, {best['total_shade_frac']*100:.0f}% shaded   |   "
        f"shortest: {short_total_len:.0f} m, {short_shade_frac*100:.0f}% shaded",
        fontsize=12)
    ax.set_aspect("equal"); ax.set_xticks([]); ax.set_yticks([])
    fig.tight_layout()
    out = "itinerary.png"
    fig.savefig(out, dpi=140, bbox_inches="tight")
    print(f"\nFigure -> {out}")

    # ----------------------------------------------------- GeoJSON for Cesium
    meta = {
        "time_jst": WHEN.strftime("%Y-%m-%dT%H:%M:00+09:00"),
        "sun_elev": round(elev, 1), "sun_azim": round(azim, 1),
        "alpha": ALPHA,
    }
    gj = build_itinerary_geojson(G, seq_nodes, seq_labels, best, as_entered, short_legs, short_seq_labels, meta)
    gj_path = write_geojson("itinerary.geojson", gj)
    print(f"GeoJSON -> {gj_path}  ({len(best['legs'])} legs, "
          f"{len(seq_labels)} stops)  — serve this next to heatsafe_cesium.html")


if __name__ == "__main__":
    main()
