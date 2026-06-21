# Heat-Safe Route — Koto-ku, Tokyo

A pedestrian routing engine that finds the **shadiest** walking path between points in Tokyo, using real building geometry to compute sun shadows at any time of day.

Built for the SDG Hackathon (24-hour build). Data: Project PLATEAU (MLIT), Koto-ku 2025.

---

## What it does

Given building footprints + heights and the sun's position at a chosen time, it:
1. Computes the shadow each building casts on the street
2. Scores every walking-street segment by what fraction sits in shade
3. Routes between points minimising a blend of sun exposure and distance

**Result:** a "coolest route" that is measurably shadier than the shortest route, and a 3D Cesium view of the city with sun-driven shadows.

**Single route at 14:00 — key numbers:**
- Shortest: 2,849 m, 13% in shade
- Coolest: 3,198 m, 51% in shade → +12% longer, **+38 pp more shaded**

---

## Project structure

```
route_shade.py        # core engine: sun position, shadows, shade-weighted routing
itinerary.py          # multi-stop itinerary optimizer (sits on top of route_shade)
route_times.py        # run the coolest route at multiple times of day
real_shade.py         # shade map on real buildings (no routing, visual check)
shade_prototype.py    # synthetic block prototype — proves the core geometry
bake_graph.py         # pre-bake scored_graph.json for the browser router
_find_bldg_coords.py  # utility: find building coords near a point
import.py             # data import helpers

heatsafe_cesium.html  # standalone CesiumJS 3D viewer with routes + sun shadows
map_planner.html      # browser-based route planner (reads scored_graph.json)
index.html            # landing page

koto_walk.graphml     # OSM walking graph, Koto-ku (1,671 nodes, 5,032 edges)
scored_graph.json     # pre-baked graph with shade scores at 09/14/16 JST
13108_koto-ku_2025_related/   # GeoJSON: parks, shelters, stations, landmarks

itinerary.geojson     # example multi-stop itinerary output
sample_itinerary.geojson
```

Output images (`*.png`) show results from the last pipeline run.

---

## Setup

```bash
pip install -r requirements.txt
```

Python 3.10+. Key libs: `shapely` 2.1, `pyproj` 3.7, `osmnx` 2.1, `networkx`, `lxml`, `matplotlib`.

---

## Data download (required to run the Python scripts)

The large PLATEAU datasets are not in this repo (total ~10 GB). Download and unzip into this folder:

| What | Link |
|---|---|
| CityGML buildings (for routing) | https://assets.cms.plateau.reearth.io/assets/ae/e2fc78-4e4a-4173-9d64-b0e02a916aee/13108_koto-ku_pref_2025_citygml_1_op.zip |
| 3D Tiles + MVT (for Cesium viewer) | https://assets.cms.plateau.reearth.io/assets/39/d2d03d-ad63-4641-ae07-44a4f7926da4/13108_koto-ku_pref_2025_3dtiles_mvt_1_op.zip |
| Dataset page | https://www.geospatial.jp/ckan/dataset/plateau-13108-koto-ku-2025 |

After unzipping, the folder layout expected by the scripts:
```
13108_koto-ku_pref_2025_citygml_1_op/udx/bldg/53394646_bldg_6697_op.gml
13108_koto-ku_pref_2025_citygml_1_op/udx/bldg/53394647_bldg_6697_op.gml
13108_koto-ku_pref_2025_citygml_1_op_bldg_3dtiles_13108_koto-ku_lod1/tileset.json
```
(The LOD1 buildings tileset lives inside the 3D Tiles zip.)

License: CC BY 4.0 / ODbL / ODC-BY (multi-licensed open data).

---

## Running

### Core routing demo
```bash
python route_shade.py
# -> route_compare.png  (shortest vs coolest at 14:00)
```

### Multi-stop itinerary
```bash
python itinerary.py
# -> itinerary.png + itinerary.geojson
```

### Route across the day
```bash
python route_times.py
# -> route_times.png  (coolest route at 09:00, 12:00, 16:00)
```

### 3D Cesium viewer
```bash
# 1. Bake the graph (one-time, takes a few minutes)
python bake_graph.py

# 2. Serve locally (CORS requires a server, not file://)
python -m http.server 8000

# 3. Open in browser
#    http://localhost:8000/heatsafe_cesium.html
```
Set `TILESET_URL` near the top of `heatsafe_cesium.html` to point at the LOD1 tileset path.

---

## How it works

**Sun position** — self-contained NOAA-style algorithm. Input: lat/lon + UTC datetime → elevation (°) + azimuth (°).

**Building shadow** — shadow length `L = height / tan(sun_elevation)`. Translate footprint in shadow direction, take union with original and convex hull.

**Shade fraction per edge** — STRtree spatial index over all shadow polygons; for each edge intersect with nearby shadows → `shade = intersection.length / edge.length`.

**Routing cost:**
```
cool_cost(edge) = length × (1 + ALPHA × (1 − shade_fraction))
```
`ALPHA = 3.0` by default. Fully shaded edge costs `1×` its length; fully sunny costs `4×`. Set `ALPHA = 0` for pure shortest-path.

---

## Key insight

Routing helps most in the morning and late afternoon when the sun is low and shadows are long. At solar noon (sun nearly overhead), shadows are short and no route choice helps much — that's the argument for **cool-off rest stops** and **arrival-time planning**.

---

## Roadmap

- [ ] Fix building coverage gap (route currently extends past the northern edge of tile data)
- [ ] Multi-stop itinerary UI in the browser
- [ ] Cool-off rest-stop insertion when leg sun exposure exceeds a threshold
- [ ] Vegetation/tree shade layer (PLATEAU `veg` data)
- [ ] Live re-routing: time slider re-runs the router and redraws the route
- [ ] ALPHA exposed as a UI speed/coolness slider
- [ ] Train-leg planning using the railway + station GeoJSON
