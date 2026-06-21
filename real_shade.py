"""
Real PLATEAU Koto-ku buildings -> path shade fraction through the day.
Parses bldg:measuredHeight + bldg:lod0RoofEdge from CityGML, reprojects
EPSG:6697 (lat/lon) -> EPSG:6677 (Tokyo metres), then runs the same
shadow/shade-fraction core as the synthetic prototype.
"""
import math, datetime as dt
from lxml import etree
import numpy as np
from shapely.geometry import Polygon, LineString
from shapely.affinity import translate
from shapely.ops import unary_union
from shapely import STRtree
from pyproj import Transformer
import matplotlib.pyplot as plt
from matplotlib.patches import Patch

GML = ["/mnt/user-data/uploads/53394646_bldg_6697_op.gml",
       "/mnt/user-data/uploads/53394647_bldg_6697_op.gml"]
NS = {"bldg": "http://www.opengis.net/citygml/building/2.0",
      "gml": "http://www.opengis.net/gml"}
TF = Transformer.from_crs(6668, 6677, always_xy=True)  # JGD2011 latlon -> CS-IX metres

# ---- sun position (NOAA-style, deg accurate) --------------------------------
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
    decl = math.asin(math.sin(e)*math.sin(L))
    ra = math.atan2(math.cos(e)*math.sin(L), math.cos(L))
    gmst = (280.46061837 + 360.98564736629*d) % 360
    H = math.radians((gmst + lon) % 360) - ra
    phi = math.radians(lat)
    alt = math.asin(math.sin(phi)*math.sin(decl) + math.cos(phi)*math.cos(decl)*math.cos(H))
    E = -math.cos(decl)*math.sin(H)
    N = math.sin(decl)*math.cos(phi) - math.cos(decl)*math.sin(phi)*math.cos(H)
    return math.degrees(alt), math.degrees(math.atan2(E, N)) % 360

# ---- shadow geometry --------------------------------------------------------
def building_shadow(fp, h, elev, azim):
    if elev <= 0: return fp
    L = h/math.tan(math.radians(elev))
    az = math.radians(azim + 180)
    moved = translate(fp, xoff=L*math.sin(az), yoff=L*math.cos(az))
    return unary_union([fp, moved, fp.union(moved).convex_hull])

def path_shade_fraction(path, shadows):
    return path.intersection(shadows).length / path.length if path.length else 0.0

# ---- parse CityGML ----------------------------------------------------------
def parse_buildings(paths):
    out = []  # (Polygon_metres, height)
    for p in paths:
        for _, b in etree.iterparse(p, tag="{%s}Building" % NS["bldg"]):
            mh = b.find("bldg:measuredHeight", NS)
            re = b.find(".//bldg:lod0RoofEdge//gml:posList", NS)
            if mh is None or re is None or not (mh.text and re.text):
                b.clear(); continue
            try:
                h = float(mh.text)
            except ValueError:
                b.clear(); continue
            v = [float(x) for x in re.text.split()]
            lats, lons = v[0::3], v[1::3]          # order is lat lon height
            xs, ys = TF.transform(lons, lats)      # -> easting, northing (m)
            ring = list(zip(xs, ys))
            if len(ring) >= 4 and h > 0:
                poly = Polygon(ring)
                if poly.is_valid and poly.area > 0:
                    out.append((poly, h))
            b.clear()
    return out

# ---- run --------------------------------------------------------------------
def main():
    print("Parsing CityGML ...")
    blds = parse_buildings(GML)
    foots = [fp for fp, _ in blds]
    hts   = [h for _, h in blds]
    print(f"  buildings parsed: {len(blds)}")
    print(f"  height range: {min(hts):.1f}-{max(hts):.1f} m, median {np.median(hts):.1f} m")

    tree = STRtree(foots)
    allpoly = unary_union(foots)
    cx, cy = allpoly.centroid.x, allpoly.centroid.y
    minx, miny, maxx, maxy = allpoly.bounds
    print(f"  extent: {maxx-minx:.0f} m x {maxy-miny:.0f} m")

    # a ~500 m walking path through the centre (2-leg dogleg). Placeholder route;
    # swap for a real OSM street / planner leg later.
    path = LineString([(cx-230, cy-60), (cx+40, cy-60), (cx+40, cy+190)])

    LAT, LON = 35.704, 139.831
    JST = dt.timezone(dt.timedelta(hours=9))
    date = dt.date(2025, 8, 1)
    hours = [7, 9, 11, 13, 15, 17]
    maxH = max(hts)

    print(f"\nPath length: {path.length:.0f} m   Date: {date}")
    print(f"{'time':>6} | {'elev':>6} | {'azim':>6} | {'#bldgs':>6} | {'shade':>6}")
    print("-"*44)
    results = []
    for h in hours:
        utc = dt.datetime(date.year,date.month,date.day,h,0,tzinfo=JST).astimezone(dt.timezone.utc)
        elev, azim = sun_position(LAT, LON, utc)
        if elev > 0:
            reach = maxH/math.tan(math.radians(max(elev,1))) + 60   # shadow reach
            near_idx = tree.query(path.buffer(reach))
            cand = [(foots[i], hts[i]) for i in near_idx]
            shad = unary_union([building_shadow(fp, ht, elev, azim) for fp, ht in cand])
        else:
            cand, shad = [], None
        frac = path_shade_fraction(path, shad) if shad is not None else 1.0
        results.append((h, elev, azim, cand, shad, frac))
        print(f"{h:>4}:00 | {elev:>5.1f}° | {azim:>5.1f}° | {len(cand):>6} | {frac*100:>5.1f}%")

    # ---- figure ----
    pad = 80
    pminx, pmaxx = path.bounds[0]-pad, path.bounds[2]+pad
    pminy, pmaxy = path.bounds[1]-pad, path.bounds[3]+pad
    view_idx = tree.query(LineString(path.coords).buffer(pad+20))
    view_blds = [(foots[i], hts[i]) for i in view_idx]

    fig, axes = plt.subplots(2, 3, figsize=(16, 11))
    for ax, (h, elev, azim, cand, shad, frac) in zip(axes.ravel(), results):
        if shad is not None and not shad.is_empty:
            gs = shad.geoms if shad.geom_type.startswith("Multi") else [shad]
            for g in gs:
                if g.geom_type == "Polygon":
                    ax.fill(*g.exterior.xy, color="#3b6ea5", alpha=0.18, lw=0, zorder=1)
        for fp, ht in view_blds:
            ax.fill(*fp.exterior.xy, color="#4a4a4a", lw=0, zorder=3)
        xs, ys = path.xy
        for i in range(len(xs)-1):
            seg = LineString([(xs[i],ys[i]),(xs[i+1],ys[i+1])])
            n = max(2, int(seg.length//6))
            for t in range(n):
                a = seg.interpolate(t/n, normalized=True)
                bb = seg.interpolate((t+1)/n, normalized=True)
                mid = LineString([a,bb]).interpolate(.5, normalized=True)
                sh = (shad is not None) and (not shad.is_empty) and shad.contains(mid)
                ax.plot([a.x,bb.x],[a.y,bb.y], color=("#1a9850" if sh else "#d73027"),
                        lw=3.2, solid_capstyle="round", zorder=5)
        if elev > 0:
            sa = math.radians(azim+180); px,py = path.interpolate(.5,normalized=True).coords[0]
            ax.annotate("", xy=(px+40*math.sin(sa), py+40*math.cos(sa)), xytext=(px,py),
                        arrowprops=dict(arrowstyle="->", color="orange", lw=2), zorder=6)
        ax.set_title(f"{h:02d}:00 JST   sun {elev:.0f}°/{azim:.0f}°   shade {frac*100:.0f}%",
                     fontsize=11)
        ax.set_xlim(pminx,pmaxx); ax.set_ylim(pminy,pmaxy)
        ax.set_aspect("equal"); ax.set_xticks([]); ax.set_yticks([])

    leg = [Patch(color="#1a9850", label="path: shaded"),
           Patch(color="#d73027", label="path: sun"),
           Patch(color="#3b6ea5", alpha=0.18, label="building shadow"),
           Patch(color="#4a4a4a", label="building footprint")]
    fig.legend(handles=leg, loc="lower center", ncol=4, frameon=False,
               bbox_to_anchor=(0.5,-0.01))
    fig.suptitle("Real PLATEAU buildings — path shade through a summer day, Koto-ku, Tokyo",
                 fontsize=14, y=0.985)
    fig.tight_layout(rect=[0,0.03,1,0.96])
    fig.savefig("/home/claude/real_shade.png", dpi=130, bbox_inches="tight")
    print("\nFigure -> /home/claude/real_shade.png")

if __name__ == "__main__":
    main()
