"""
Coolest-route vs shortest-route on the real Koto-ku walking network.
- OSM walking graph (OSMnx GraphML)  -> edges
- PLATEAU buildings (CityGML)        -> shadows at a chosen time
- shade fraction per edge            -> routing weight
- A* shortest (by length) vs coolest (shade-weighted), with before/after stats
"""
import math, datetime as dt
from pathlib import Path
import networkx as nx
import numpy as np
from lxml import etree
from shapely.geometry import Polygon, LineString
from shapely.affinity import translate
from shapely.ops import unary_union
from shapely import STRtree
import shapely.wkt as wkt
from pyproj import Transformer
import matplotlib.pyplot as plt
from matplotlib.patches import Patch
from matplotlib.lines import Line2D

_HERE = Path(__file__).parent
_BLDG = _HERE / "13108_koto-ku_pref_2025_citygml_1_op" / "udx" / "bldg"
GRAPH = str(_HERE / "koto_walk.graphml")
GML = [str(_BLDG / "53394646_bldg_6697_op.gml"),
       str(_BLDG / "53394647_bldg_6697_op.gml")]
NS = {"bldg": "http://www.opengis.net/citygml/building/2.0",
      "gml": "http://www.opengis.net/gml"}
TF = Transformer.from_crs(6668, 6677, always_xy=True)   # lon/lat -> Tokyo metres

# ---------------------------------------------------------------- sun + shadow
def sun_position(lat, lon, when_utc):
    y, m = when_utc.year, when_utc.month
    if m <= 2: y -= 1; m += 12
    D = when_utc.day + (when_utc.hour + when_utc.minute/60)/24
    A = y//100; B = 2 - A + A//4
    jd = math.floor(365.25*(y+4716)) + math.floor(30.6001*(m+1)) + D + B - 1524.5
    d = jd - 2451545.0
    g = math.radians((357.529 + 0.98560028*d) % 360)
    q = (280.459 + 0.98564736*d) % 360
    L = math.radians((q + 1.915*math.sin(g) + 0.020*math.sin(2*g)) % 360)
    e = math.radians(23.439 - 0.00000036*d)
    decl = math.asin(math.sin(e)*math.sin(L)); ra = math.atan2(math.cos(e)*math.sin(L), math.cos(L))
    gmst = (280.46061837 + 360.98564736629*d) % 360
    H = math.radians((gmst + lon) % 360) - ra; phi = math.radians(lat)
    alt = math.asin(math.sin(phi)*math.sin(decl) + math.cos(phi)*math.cos(decl)*math.cos(H))
    E = -math.cos(decl)*math.sin(H); N = math.sin(decl)*math.cos(phi) - math.cos(decl)*math.sin(phi)*math.cos(H)
    return math.degrees(alt), math.degrees(math.atan2(E, N)) % 360

def building_shadow(fp, h, elev, azim):
    L = h/math.tan(math.radians(elev)); az = math.radians(azim + 180)
    moved = translate(fp, xoff=L*math.sin(az), yoff=L*math.cos(az))
    return unary_union([fp, moved, fp.union(moved).convex_hull])

# ---------------------------------------------------------------- parse bldgs
def parse_buildings(paths):
    out = []
    for p in paths:
        for _, b in etree.iterparse(p, tag="{%s}Building" % NS["bldg"]):
            mh = b.find("bldg:measuredHeight", NS)
            re = b.find(".//bldg:lod0RoofEdge//gml:posList", NS)
            if mh is not None and re is not None and mh.text and re.text:
                try: h = float(mh.text)
                except ValueError: h = 0
                v = [float(x) for x in re.text.split()]
                xs, ys = TF.transform(v[1::3], v[0::3])     # lon,lat -> m
                poly = Polygon(list(zip(xs, ys)))
                if h > 0 and poly.is_valid and poly.area > 0:
                    out.append((poly, h))
            b.clear()
    return out

# ---------------------------------------------------------------- load graph
def load_graph_metres(path):
    G = nx.read_graphml(path)
    xy = {n: TF.transform(float(d["x"]), float(d["y"])) for n, d in G.nodes(data=True)}
    nx.set_node_attributes(G, {n: p[0] for n, p in xy.items()}, "X")
    nx.set_node_attributes(G, {n: p[1] for n, p in xy.items()}, "Y")
    for u, v, k, d in G.edges(keys=True, data=True):
        if "geometry" in d:                                # curved: reproject WKT
            ll = wkt.loads(d["geometry"])
            xs, ys = TF.transform([c[0] for c in ll.coords], [c[1] for c in ll.coords])
            geom = LineString(list(zip(xs, ys)))
        else:                                              # straight u->v
            geom = LineString([xy[u], xy[v]])
        d["geom_m"] = geom
        d["length"] = float(d.get("length", geom.length))
    return G, xy

# ---------------------------------------------------------------- main
def main():
    print("Parsing buildings ..."); blds = parse_buildings(GML)
    foots = [fp for fp, _ in blds]; hts = [h for _, h in blds]
    print(f"  {len(blds)} buildings")
    print("Loading graph ..."); G, xy = load_graph_metres(GRAPH)
    print(f"  {G.number_of_nodes()} nodes, {G.number_of_edges()} edges")

    # sun at demo time
    LAT, LON = 35.704, 139.836
    JST = dt.timezone(dt.timedelta(hours=9))
    when = dt.datetime(2025, 8, 1, 14, 0, tzinfo=JST)
    elev, azim = sun_position(LAT, LON, when.astimezone(dt.timezone.utc))
    print(f"\nTime {when:%Y-%m-%d %H:%M} JST  ->  sun elevation {elev:.1f}°, azimuth {azim:.1f}°")

    # shadow map + spatial index
    print("Building shadow map ...")
    shadows = [building_shadow(fp, h, elev, azim) for fp, h in blds]
    stree = STRtree(shadows)

    # shade fraction per edge
    print("Scoring edges ...")
    ALPHA = 3.0   # how strongly we avoid sun: sunny edge costs up to (1+ALPHA)x
    for u, v, k, d in G.edges(keys=True, data=True):
        ln = d["geom_m"]
        cand = stree.query(ln)
        shaded = 0.0
        if len(cand):
            shade_here = unary_union([shadows[i] for i in cand])
            shaded = ln.intersection(shade_here).length
        frac = shaded/ln.length if ln.length else 0.0
        d["shade"] = frac
        d["cool_cost"] = d["length"] * (1 + ALPHA*(1 - frac))   # sun is penalised

    # pick origin/destination: nearest nodes to SW and NE of the network
    X = np.array([xy[n][0] for n in G.nodes()]); Y = np.array([xy[n][1] for n in G.nodes()])
    nodes = list(G.nodes())
    sw = (X.min(), Y.min()); ne = (X.max(), Y.max())
    orig = nodes[int(np.argmin((X-sw[0])**2 + (Y-sw[1])**2))]
    dest = nodes[int(np.argmin((X-ne[0])**2 + (Y-ne[1])**2))]

    def route_stats(path):
        segs, tot_len, shaded_len = [], 0.0, 0.0
        for a, b in zip(path[:-1], path[1:]):
            dd = min(G.get_edge_data(a, b).values(), key=lambda e: e["length"])
            segs.append(dd["geom_m"]); tot_len += dd["length"]
            shaded_len += dd["shade"]*dd["length"]
        return segs, tot_len, shaded_len/tot_len if tot_len else 0

    p_short = nx.shortest_path(G, orig, dest, weight="length")
    p_cool  = nx.shortest_path(G, orig, dest, weight="cool_cost")
    s_seg, s_len, s_shade = route_stats(p_short)
    c_seg, c_len, c_shade = route_stats(p_cool)

    print("\n================ ROUTE COMPARISON ================")
    print(f"{'':10} | {'length':>8} | {'in shade':>9}")
    print("-"*36)
    print(f"{'shortest':10} | {s_len:>6.0f} m | {s_shade*100:>7.0f} %")
    print(f"{'coolest':10} | {c_len:>6.0f} m | {c_shade*100:>7.0f} %")
    print("-"*36)
    print(f"coolest route is {c_len-s_len:+.0f} m longer "
          f"({(c_len/s_len-1)*100:+.0f}%) but {(c_shade-s_shade)*100:+.0f} "
          f"percentage-points more shaded")

    # -------------------------------------------------- figure
    fig, ax = plt.subplots(figsize=(13, 9))
    sm = unary_union(shadows)
    for g in (sm.geoms if sm.geom_type.startswith("Multi") else [sm]):
        if g.geom_type == "Polygon":
            ax.fill(*g.exterior.xy, color="#3b6ea5", alpha=0.12, lw=0, zorder=1)
    for fp in foots:
        ax.fill(*fp.exterior.xy, color="#5a5a5a", lw=0, zorder=2)
    # all walk edges faint
    for u, v, k, d in G.edges(keys=True, data=True):
        x, y = d["geom_m"].xy; ax.plot(x, y, color="#cccccc", lw=0.6, zorder=3)
    # routes
    for seg in s_seg:
        x, y = seg.xy; ax.plot(x, y, color="#d73027", lw=3.5, zorder=5)
    for seg in c_seg:
        x, y = seg.xy; ax.plot(x, y, color="#1a9850", lw=3.5, zorder=6)
    for nd, mk, lab in [(orig, "o", "start"), (dest, "s", "end")]:
        ax.scatter(*xy[nd], c="black", s=90, zorder=7, marker=mk)
    ax.set_title(f"Coolest vs shortest walking route — Koto-ku, {when:%H:%M} JST "
                 f"(sun {elev:.0f}°/{azim:.0f}°)\n"
                 f"shortest: {s_len:.0f} m, {s_shade*100:.0f}% shade   |   "
                 f"coolest: {c_len:.0f} m, {c_shade*100:.0f}% shade", fontsize=12)
    leg = [Line2D([],[],color="#d73027",lw=3.5,label=f"shortest route ({s_shade*100:.0f}% shade)"),
           Line2D([],[],color="#1a9850",lw=3.5,label=f"coolest route ({c_shade*100:.0f}% shade)"),
           Patch(color="#3b6ea5", alpha=0.12, label="building shadow"),
           Patch(color="#5a5a5a", label="building")]
    ax.legend(handles=leg, loc="upper left", fontsize=10, framealpha=0.9)
    ax.set_aspect("equal"); ax.set_xticks([]); ax.set_yticks([])
    fig.tight_layout()
    fig.savefig("/home/claude/route_compare.png", dpi=140, bbox_inches="tight")
    print("\nFigure -> /home/claude/route_compare.png")

if __name__ == "__main__":
    main()
