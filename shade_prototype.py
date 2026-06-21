"""
Heat-Safe Planner -- shade-fraction prototype (synthetic block)
================================================================
Computes how much of a walking path is in building shade at a given time,
using only: building footprints + heights, and the sun's position.

This is the *computation* core (steps 3-4 from the plan):
  3. sun position  -> elevation + azimuth for a place & time
  4. shadow polys  -> project each footprint, union, intersect with the path
     -> shade fraction (0 = full sun, 1 = full shade)

Everything here is exact geometry. No ML, no guessing.
To run on REAL data: replace make_synthetic_block() with a loader that
returns [(shapely Polygon, height_m), ...] reprojected to a METRIC CRS
(for Tokyo: EPSG:6677). The rest is unchanged.
"""

import math
import datetime as dt
import numpy as np
from shapely.geometry import Polygon, LineString, box
from shapely.affinity import translate
from shapely.ops import unary_union
import matplotlib.pyplot as plt
from matplotlib.patches import Patch

# --------------------------------------------------------------------------
# STEP 3 -- Sun position (NOAA-style algorithm, self-contained, ~deg accurate)
# Returns (elevation_deg, azimuth_deg) where azimuth is clockwise from North.
# --------------------------------------------------------------------------
def sun_position(lat_deg, lon_deg, when_utc):
    # Julian day -> days since J2000.0
    y, m = when_utc.year, when_utc.month
    if m <= 2:
        y -= 1; m += 12
    D = when_utc.day + (when_utc.hour + when_utc.minute/60 + when_utc.second/3600) / 24
    A = y // 100
    B = 2 - A + A // 4
    jd = (math.floor(365.25*(y+4716)) + math.floor(30.6001*(m+1))
          + D + B - 1524.5)
    d = jd - 2451545.0

    g = math.radians((357.529 + 0.98560028*d) % 360)            # mean anomaly
    q = (280.459 + 0.98564736*d) % 360                          # mean longitude
    L = math.radians((q + 1.915*math.sin(g) + 0.020*math.sin(2*g)) % 360)  # ecliptic lon
    e = math.radians(23.439 - 0.00000036*d)                     # obliquity

    decl = math.asin(math.sin(e)*math.sin(L))                   # declination
    ra = math.atan2(math.cos(e)*math.sin(L), math.cos(L))       # right ascension
    gmst = (280.46061837 + 360.98564736629*d) % 360             # greenwich sidereal
    lmst = math.radians((gmst + lon_deg) % 360)                 # local sidereal
    H = lmst - ra                                               # hour angle

    phi = math.radians(lat_deg)
    alt = math.asin(math.sin(phi)*math.sin(decl) +
                    math.cos(phi)*math.cos(decl)*math.cos(H))
    # azimuth clockwise from North via East/North components
    E = -math.cos(decl)*math.sin(H)
    N = math.sin(decl)*math.cos(phi) - math.cos(decl)*math.sin(phi)*math.cos(H)
    az = math.degrees(math.atan2(E, N)) % 360
    return math.degrees(alt), az


# --------------------------------------------------------------------------
# STEP 4 -- Shadow geometry
# --------------------------------------------------------------------------
def building_shadow(footprint, height, sun_elev_deg, sun_azim_deg):
    """Ground shadow polygon for one building. Assumes flat ground (z=0)."""
    if sun_elev_deg <= 0:
        return footprint                      # sun down: treat as shaded blob
    L = height / math.tan(math.radians(sun_elev_deg))   # shadow length (m)
    az = math.radians(sun_azim_deg + 180.0)             # shadow points away from sun
    dx, dy = L*math.sin(az), L*math.cos(az)             # east, north (metres)
    moved = translate(footprint, xoff=dx, yoff=dy)
    # union of footprint, its projected copy, and the swept band between them
    return unary_union([footprint, moved,
                        footprint.union(moved).convex_hull])

def shadow_union(buildings, sun_elev_deg, sun_azim_deg):
    polys = [building_shadow(fp, h, sun_elev_deg, sun_azim_deg)
             for fp, h in buildings]
    return unary_union(polys)

def path_shade_fraction(path_line, shadows):
    """Fraction of the path's length that falls inside the shadow union."""
    if path_line.length == 0:
        return 0.0
    shaded = path_line.intersection(shadows).length
    return shaded / path_line.length


# --------------------------------------------------------------------------
# Synthetic block: a few rectangular buildings (footprint, height_m) + a path.
# Coordinates are local metres (x = east, y = north). ~200 m x 200 m block.
# --------------------------------------------------------------------------
def make_synthetic_block():
    buildings = [
        (box(20,  30,  60,  90),  45),   # tall block, SW
        (box(80,  20, 120,  70),  18),   # low-rise
        (box(140, 40, 180, 110),  30),   # mid-rise, E
        (box(50, 120, 100, 170),  60),   # tower, N
        (box(120,120, 170, 160),  12),   # squat, NE
    ]
    # a walking path running west->east along y≈100, then north
    path = LineString([(5, 100), (95, 100), (160, 100), (160, 175)])
    return buildings, path


# --------------------------------------------------------------------------
# Run: sweep across a hot summer day in Koto-ku, Tokyo.
# --------------------------------------------------------------------------
def main():
    LAT, LON = 35.673, 139.817          # Koto-ku, Tokyo
    JST = dt.timezone(dt.timedelta(hours=9))
    date = dt.date(2025, 8, 1)          # hot summer day
    hours = [7, 9, 11, 13, 15, 17]

    buildings, path = make_synthetic_block()

    print(f"Location: Koto-ku, Tokyo ({LAT}N, {LON}E)   Date: {date}")
    print(f"Path length: {path.length:.0f} m\n")
    print(f"{'time(JST)':>9} | {'sun elev':>8} | {'sun azim':>8} | {'shade %':>7}")
    print("-"*44)

    results = []
    for h in hours:
        local = dt.datetime(date.year, date.month, date.day, h, 0, tzinfo=JST)
        utc = local.astimezone(dt.timezone.utc)
        elev, azim = sun_position(LAT, LON, utc)
        shad = shadow_union(buildings, elev, azim)
        frac = path_shade_fraction(path, shad)
        results.append((h, elev, azim, shad, frac))
        print(f"{h:>6}:00 | {elev:>7.1f}° | {azim:>7.1f}° | {frac*100:>6.1f}%")

    # ---- figure: one panel per time of day ----
    fig, axes = plt.subplots(2, 3, figsize=(15, 10))
    for ax, (h, elev, azim, shad, frac) in zip(axes.ravel(), results):
        # shadows
        if not shad.is_empty:
            geoms = shad.geoms if shad.geom_type.startswith("Multi") else [shad]
            for g in geoms:
                ax.fill(*g.exterior.xy, color="#3b6ea5", alpha=0.25, zorder=1)
        # buildings
        for fp, ht in buildings:
            ax.fill(*fp.exterior.xy, color="#555", zorder=3)
            c = fp.centroid
            ax.text(c.x, c.y, f"{ht}m", color="white", ha="center",
                    va="center", fontsize=8, zorder=4)
        # path coloured by shade: sample midpoints of small segments
        xs, ys = path.xy
        for i in range(len(xs)-1):
            seg = LineString([(xs[i], ys[i]), (xs[i+1], ys[i+1])])
            steps = max(2, int(seg.length // 5))
            for t in range(steps):
                a = seg.interpolate(t/steps, normalized=True)
                b = seg.interpolate((t+1)/steps, normalized=True)
                mid = LineString([a, b]).interpolate(0.5, normalized=True)
                shaded = (not shad.is_empty) and shad.contains(mid)
                ax.plot([a.x, b.x], [a.y, b.y],
                        color=("#1a9850" if shaded else "#d73027"),
                        lw=4, solid_capstyle="round", zorder=5)
        # sun direction arrow (from sun, pointing in shadow direction)
        if elev > 0:
            sa = math.radians(azim + 180)
            ax.annotate("", xy=(100+25*math.sin(sa), 100+25*math.cos(sa)),
                        xytext=(100, 100),
                        arrowprops=dict(arrowstyle="->", color="orange", lw=2),
                        zorder=6)
        ax.set_title(f"{h:02d}:00 JST   sun {elev:.0f}° alt / {azim:.0f}° az"
                     f"\npath shade = {frac*100:.0f}%", fontsize=11)
        ax.set_xlim(-10, 210); ax.set_ylim(-10, 210)
        ax.set_aspect("equal"); ax.set_xticks([]); ax.set_yticks([])

    legend = [Patch(color="#1a9850", label="path: shaded"),
              Patch(color="#d73027", label="path: sun"),
              Patch(color="#3b6ea5", alpha=0.25, label="building shadow"),
              Patch(color="#555", label="building (label = height)")]
    fig.legend(handles=legend, loc="lower center", ncol=4, frameon=False,
               bbox_to_anchor=(0.5, -0.01))
    fig.suptitle("Path shade through a summer day — Koto-ku, Tokyo "
                 "(synthetic block)", fontsize=14, y=0.98)
    fig.tight_layout(rect=[0, 0.03, 1, 0.96])
    out = "/home/claude/shade_demo.png"
    fig.savefig(out, dpi=130, bbox_inches="tight")
    print(f"\nFigure saved -> {out}")


if __name__ == "__main__":
    main()
