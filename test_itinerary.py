"""Smoke test for the new optimizer logic on synthetic data (no Tokyo files needed).
Verifies: (A) score_all_edges produces correct shade fraction + cool_cost,
          (B) plan_leg routes COOLEST (takes shaded detour over sunny direct edge),
          (C) nearest_node snaps correctly,
          (D) plan_itinerary picks the lower-cost visit order.
"""
import networkx as nx
from shapely.geometry import Polygon, LineString
import itinerary as it
from route_shade import TF

ALPHA = it.ALPHA  # 3.0
ok = True
def check(name, cond):
    global ok
    print(f"  [{'PASS' if cond else 'FAIL'}] {name}")
    ok = ok and cond

# ---------------------------------------------------------------- (A) scoring
print("A) score_all_edges — shadow geometry + cool_cost formula")
# one 10x10 building, 10 m tall; sun in the WEST (azimuth 270), 45 deg up
# -> shadow length = 10/tan(45)=10 m, cast toward the EAST (+x).
bld = (Polygon([(0, 0), (10, 0), (10, 10), (0, 10)]), 10.0)
elev, azim = 45.0, 270.0
Gs = nx.MultiDiGraph()
Gs.add_node("p"); Gs.add_node("q"); Gs.add_node("r"); Gs.add_node("s")
shaded_edge = LineString([(11, 5), (18, 5)])   # sits inside the eastward shadow
sunny_edge  = LineString([(40, 5), (50, 5)])   # far from any shadow
for (a, b, geom) in [("p", "q", shaded_edge), ("r", "s", sunny_edge)]:
    Gs.add_edge(a, b, geom_m=geom, length=geom.length)
it.score_all_edges(Gs, [bld], elev, azim, ALPHA)
fs = Gs["p"]["q"][0]["shade"]; fu = Gs["r"]["s"][0]["shade"]
check("shaded edge mostly in shade (>0.8)", fs > 0.8)
check("sunny edge barely shaded (<0.05)", fu < 0.05)
cc = Gs["p"]["q"][0]["cool_cost"]
expect = shaded_edge.length * (1 + ALPHA * (1 - fs))
check("cool_cost matches length*(1+ALPHA*(1-frac))", abs(cc - expect) < 1e-6)

# ---------------------------------------------------------------- (B,D) routing
print("B) plan_leg — picks the shaded detour over the sunny direct edge")
G = nx.MultiDiGraph()
coords = {"S": (0, 0), "A": (100, 0), "B": (0, 100), "M": (50, -20)}
for n, (x, y) in coords.items():
    G.add_node(n, X=float(x), Y=float(y))

def add(u, v, length, cool):
    g = LineString([coords[u], coords[v]])
    for a, b in ((u, v), (v, u)):
        G.add_edge(a, b, geom_m=g, length=float(length),
                   shade=1 - (cool / length - 1) / ALPHA, cool_cost=float(cool))

add("S", "A", 100, 400)      # direct S-A: sunny -> cool_cost 400
add("S", "M", 70, 70)        # detour via M: both legs shaded
add("M", "A", 70, 70)        # detour total cool_cost 140 < 400
add("A", "B", 141, 564)      # A-B sunny
add("S", "B", 100, 400)      # S-B sunny

leg = it.plan_leg(G, "S", "A")
check("coolest S->A goes via M (detour)", leg["path"] == ["S", "M", "A"])
check("coolest S->A length is 140 m (not 100)", abs(leg["length"] - 140) < 1e-6)

print("C) nearest_node — snaps a lon/lat to the closest node")
# place two nodes at the metric coords of two real lon/lats, then query one
ll1 = (139.840, 35.7055); ll2 = (139.846, 35.7030)
x1, y1 = TF.transform(*ll1); x2, y2 = TF.transform(*ll2)
Gn = nx.MultiDiGraph()
Gn.add_node("n1", X=x1, Y=y1); Gn.add_node("n2", X=x2, Y=y2)
node, dist = it.nearest_node(Gn, *ll1)
check("snaps to the matching node", node == "n1")
check("snap distance ~0 m", dist < 1.0)

print("D) plan_itinerary — picks the lower-cost order (S->A->B beats S->B->A)")
# Clean triangle, direct edges only, no shortcut node. Costs chosen so the
# cheapest path between each pair is unambiguous:
#   S-A=100, A-B=500, S-B=900  ->  cheapest S-B is via A (100+500=600).
#   order S->A->B = 100 + 500              = 600
#   order S->B->A = 600(via A) + 500       = 1100
Gt = nx.MultiDiGraph()
tcoords = {"S": (0, 0), "A": (100, 0), "B": (0, 100)}
for n, (x, y) in tcoords.items():
    Gt.add_node(n, X=float(x), Y=float(y))
def addt(u, v, length, cool):
    g = LineString([tcoords[u], tcoords[v]])
    for a, b in ((u, v), (v, u)):
        Gt.add_edge(a, b, geom_m=g, length=float(length),
                    shade=1 - (cool / length - 1) / ALPHA, cool_cost=float(cool))
addt("S", "A", 100, 100)
addt("A", "B", 100, 500)
addt("S", "B", 100, 900)
res = it.plan_itinerary(Gt, "S", ["A", "B"])
best = res[0]
check("two orders evaluated", len(res) == 2)
check("best order is S->A->B", best["order"] == (0, 1))
check("best total_cost = 600", abs(best["total_cost"] - 600) < 1e-6)
worst = [r for r in res if r["order"] == (1, 0)][0]
check("worst order S->B->A total_cost = 1100", abs(worst["total_cost"] - 1100) < 1e-6)

print("E) build_itinerary_geojson — valid FeatureCollection, lon/lat round-trips")
import json as _json
# build nodes from REAL Tokyo lon/lats (inside coverage) -> metres, so the
# exporter's inverse transform should recover the originals.
lls = {"S": (139.8320, 35.7045), "A": (139.8400, 35.7055), "B": (139.8460, 35.7030)}
Gg = nx.MultiDiGraph()
mxy = {}
for n, (lo, la) in lls.items():
    x, y = TF.transform(lo, la)
    mxy[n] = (x, y)
    Gg.add_node(n, X=x, Y=y)
def addg(u, v, cool):
    g = LineString([mxy[u], mxy[v]]); L = g.length
    for a, b in ((u, v), (v, u)):
        Gg.add_edge(a, b, geom_m=g, length=L, shade=0.5, cool_cost=cool)
addg("S", "A", 100); addg("A", "B", 100); addg("S", "B", 900)
resg = it.plan_itinerary(Gg, "S", ["A", "B"])
bestg = resg[0]
seq_nodes = ["S"] + [["A", "B"][i] for i in bestg["order"]]
seq_labels = ["Start"] + [["A", "B"][i] for i in bestg["order"]]
gj = it.build_itinerary_geojson(Gg, seq_nodes, seq_labels, bestg, bestg,
                                {"time_jst": "x", "sun_elev": 0, "sun_azim": 0, "alpha": 3.0})
s = _json.dumps(gj); gj2 = _json.loads(s)             # serialises cleanly
legs = [f for f in gj["features"] if f["properties"]["kind"] == "leg"]
stops = [f for f in gj["features"] if f["properties"]["kind"] == "stop"]
check("FeatureCollection type", gj["type"] == "FeatureCollection")
check("2 legs + 3 stops", len(legs) == 2 and len(stops) == 3)
check("every leg is a LineString with >=2 coords",
      all(f["geometry"]["type"] == "LineString" and len(f["geometry"]["coordinates"]) >= 2
          for f in legs))
# the 'Start' stop point should round-trip back to its original lon/lat
start_pt = next(f for f in stops if f["properties"]["label"] == "Start")["geometry"]["coordinates"]
check("Start point lon round-trips", abs(start_pt[0] - lls["S"][0]) < 1e-5)
check("Start point lat round-trips", abs(start_pt[1] - lls["S"][1]) < 1e-5)
check("coords are [lon,lat] in Tokyo range",
      all(139 < c[0] < 140 and 35 < c[1] < 36
          for f in legs for c in f["geometry"]["coordinates"]))
check("metadata carries order + totals",
      gj["metadata"]["order"] == seq_labels and "total_shade_pct" in gj["metadata"])

print("\nRESULT:", "ALL PASS" if ok else "FAILURES ABOVE")
