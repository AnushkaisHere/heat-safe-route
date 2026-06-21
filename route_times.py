"""
Coolest vs shortest route at THREE times of day, same start/end.
Reuses parsing/graph once; recomputes shadows + edge shade + routes per time.
"""
import math, datetime as dt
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

GRAPH = "/mnt/user-data/uploads/koto_walk.graphml"
GML = ["/mnt/user-data/uploads/53394646_bldg_6697_op.gml",
       "/mnt/user-data/uploads/53394647_bldg_6697_op.gml"]
NS = {"bldg": "http://www.opengis.net/citygml/building/2.0",
      "gml": "http://www.opengis.net/gml"}
TF = Transformer.from_crs(6668, 6677, always_xy=True)
ALPHA = 3.0
TIMES = [9, 12, 16]                       # JST hours
LAT, LON = 35.704, 139.836
DATE = dt.date(2025, 8, 1)

def sun_position(lat, lon, w):
    y, m = w.year, w.month
    if m <= 2: y -= 1; m += 12
    D = w.day + (w.hour + w.minute/60)/24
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
                xs, ys = TF.transform(v[1::3], v[0::3])
                poly = Polygon(list(zip(xs, ys)))
                if h > 0 and poly.is_valid and poly.area > 0:
                    out.append((poly, h))
            b.clear()
    return out

def load_graph(path):
    G = nx.read_graphml(path)
    xy = {n: TF.transform(float(d["x"]), float(d["y"])) for n, d in G.nodes(data=True)}
    for u, v, k, d in G.edges(keys=True, data=True):
        if "geometry" in d:
            ll = wkt.loads(d["geometry"])
            xs, ys = TF.transform([c[0] for c in ll.coords], [c[1] for c in ll.coords])
            d["geom_m"] = LineString(list(zip(xs, ys)))
        else:
            d["geom_m"] = LineString([xy[u], xy[v]])
        d["length"] = float(d.get("length", d["geom_m"].length))
    return G, xy

def main():
    print("Parsing buildings ..."); blds = parse_buildings(GML)
    foots = [fp for fp, _ in blds]
    print(f"  {len(blds)} buildings")
    print("Loading graph ..."); G, xy = load_graph(GRAPH)

    X = np.array([xy[n][0] for n in G.nodes()]); Y = np.array([xy[n][1] for n in G.nodes()])
    nodes = list(G.nodes())
    orig = nodes[int(np.argmin((X-X.min())**2 + (Y-Y.min())**2))]
    dest = nodes[int(np.argmin((X-X.max())**2 + (Y-Y.max())**2))]

    def stats(path):
        seg, tl, sl = [], 0.0, 0.0
        for a, b in zip(path[:-1], path[1:]):
            dd = min(G.get_edge_data(a, b).values(), key=lambda e: e["length"])
            seg.append(dd["geom_m"]); tl += dd["length"]; sl += dd["shade"]*dd["length"]
        return seg, tl, (sl/tl if tl else 0)

    JST = dt.timezone(dt.timedelta(hours=9))
    panels = []
    print(f"\n{'time':>6} | {'sun':>11} | {'shortest':>18} | {'coolest':>18}")
    print("-"*66)
    for hr in TIMES:
        when = dt.datetime(DATE.year, DATE.month, DATE.day, hr, 0, tzinfo=JST)
        elev, azim = sun_position(LAT, LON, when.astimezone(dt.timezone.utc))
        shadows = [building_shadow(fp, h, elev, azim) for fp, h in blds]
        st = STRtree(shadows)
        for u, v, k, d in G.edges(keys=True, data=True):
            ln = d["geom_m"]; cand = st.query(ln); sh = 0.0
            if len(cand):
                sh = ln.intersection(unary_union([shadows[i] for i in cand])).length
            d["shade"] = sh/ln.length if ln.length else 0.0
            d["cool_cost"] = d["length"]*(1 + ALPHA*(1 - d["shade"]))
        ps = nx.shortest_path(G, orig, dest, weight="length")
        pc = nx.shortest_path(G, orig, dest, weight="cool_cost")
        s_seg, s_len, s_sh = stats(ps)
        c_seg, c_len, c_sh = stats(pc)
        sm = unary_union(shadows)
        panels.append((hr, elev, azim, sm, s_seg, s_len, s_sh, c_seg, c_len, c_sh))
        print(f"{hr:>4}h | {elev:>4.0f}°/{azim:>4.0f}° | "
              f"{s_len:>6.0f} m / {s_sh*100:>3.0f}% shade | "
              f"{c_len:>6.0f} m / {c_sh*100:>3.0f}% shade")

    fig, axes = plt.subplots(3, 1, figsize=(15, 17))
    for ax, (hr, elev, azim, sm, s_seg, s_len, s_sh, c_seg, c_len, c_sh) in zip(axes, panels):
        for g in (sm.geoms if sm.geom_type.startswith("Multi") else [sm]):
            if g.geom_type == "Polygon":
                ax.fill(*g.exterior.xy, color="#3b6ea5", alpha=0.12, lw=0, zorder=1)
        for fp in foots:
            ax.fill(*fp.exterior.xy, color="#5a5a5a", lw=0, zorder=2)
        for u, v, k, d in G.edges(keys=True, data=True):
            x, y = d["geom_m"].xy; ax.plot(x, y, color="#cfcfcf", lw=0.5, zorder=3)
        for seg in s_seg:
            x, y = seg.xy; ax.plot(x, y, color="#d73027", lw=3.4, zorder=5)
        for seg in c_seg:
            x, y = seg.xy; ax.plot(x, y, color="#1a9850", lw=3.4, zorder=6)
        ax.scatter(*xy[orig], c="k", s=80, marker="o", zorder=7)
        ax.scatter(*xy[dest], c="k", s=80, marker="s", zorder=7)
        ax.set_title(f"{hr:02d}:00 JST  (sun {elev:.0f}°/{azim:.0f}°)   "
                     f"shortest {s_len:.0f} m / {s_sh*100:.0f}% shade   ·   "
                     f"coolest {c_len:.0f} m / {c_sh*100:.0f}% shade", fontsize=12)
        ax.set_aspect("equal"); ax.set_xticks([]); ax.set_yticks([])
    leg = [Line2D([],[],color="#d73027",lw=3.4,label="shortest route"),
           Line2D([],[],color="#1a9850",lw=3.4,label="coolest route"),
           Patch(color="#3b6ea5", alpha=0.12, label="building shadow"),
           Patch(color="#5a5a5a", label="building")]
    fig.legend(handles=leg, loc="lower center", ncol=4, frameon=False, bbox_to_anchor=(0.5,0.005))
    fig.suptitle("Coolest route shifts through the day — same start/end, Koto-ku, Tokyo",
                 fontsize=15, y=0.997)
    fig.tight_layout(rect=[0,0.02,1,0.99])
    fig.savefig("/home/claude/route_times.png", dpi=135, bbox_inches="tight")
    print("\nFigure -> /home/claude/route_times.png")

if __name__ == "__main__":
    main()
