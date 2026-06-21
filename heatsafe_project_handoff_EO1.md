# Heat-Safe Route — Project Handoff & Build Log

**Purpose of this file:** a complete record of what we built, the data we used, the methods, the results, how to run it, the problems we hit, and what to do next — so we can pick up exactly where we left off.

**Project:** Heat-Safe Itinerary Planner (extension of "Heat-Safe Route Navigation — the coolest way to walk"). SDG hackathon, Tokyo, 24-hour build. The slice built so far is the **single-route shade engine + 3D visualization**, which is the per-leg engine the multi-stop planner will sit on top of.

**Status at handoff:** The full computational core works on real Tokyo data — buildings → shadows → per-edge shade → shade-weighted routing → before/after numbers — and the 3D Cesium view renders the city with the routes. One open issue: building tile coverage only spans part of the route (see §8 and §10).

---

## 1. What the system does (in one paragraph)

Given building footprints + heights and the sun's position at a chosen time, it computes the shadow each building casts on the street, scores every walking-street segment by what fraction of it sits in shade, and then routes between two points minimizing a blend of **sun exposure** and **distance**. The result: a "coolest route" that is measurably shadier than the shortest route, and a 3D view of the city with the route drawn over it and sun-driven shadows.

---

## 2. Environment & key constraints

- **Build language:** Python (geometry/routing) + a standalone HTML/JS file (CesiumJS) for 3D.
- **Python libs:** `shapely` 2.1, `numpy`, `matplotlib`, `pyproj` 3.7, `lxml`, `networkx`, `osmnx` 2.1.
- **CRS rule:** all geometry computed in **EPSG:6677** (JGD2011 Plane Rectangular CS IX — Tokyo, metres). Source data is reprojected into it; for Cesium, routes are converted back to lon/lat (EPSG:4326).
- **Demo constraint (from the PRD):** *no live external API at presentation time.* Everything is cached / served locally. The Cesium tileset is served from a local `python -m http.server`, not the live PLATEAU CDN.
- **Note on data fetching:** the assistant's sandbox can only reach software package registries, not data hosts (PLATEAU, OSM, etc.). So the workflow has been: **user downloads the data, uploads it, assistant processes it.** This is why files were uploaded rather than fetched.

---

## 3. Data inventory (exactly what we used)

All from **Project PLATEAU** (MLIT, Japan), **Koto-ku, city code 13108, FY2025 (spec v5)**. License: open (CC BY 4.0 / ODbL / ODC-BY, multi-licensed).

### Buildings (used for shade) — CityGML
- Files: `53394646_bldg_6697_op.gml`, `53394647_bldg_6697_op.gml`
- CityGML 2.0; CRS **EPSG:6697** (JGD2011 lat/lon/height; coordinate order **lat lon height**).
- ~3,694 buildings per file; **7,964 parsed total** (after validity filtering).
- Each building has `bldg:measuredHeight` (m) and an `bldg:lod0RoofEdge` outline (the 2D footprint we use), plus `lod1Solid` and sometimes `lod2Solid`.
- Height range parsed: 1.3–70 m, **median ~8.3 m** (dense low-rise neighborhood).
- Combined coverage bbox (this is the area with building data):
  - **south 35.6996, north 35.7084, west 139.8247, east 139.8503** (~2.3 km E–W × ~1 km N–S, two adjacent 1 km mesh tiles).

### Walking network (used for routing) — OSM via OSMnx
- File: `koto_walk.graphml`
- Built with `ox.graph_from_bbox((139.8247, 35.6996, 139.8503, 35.7084), network_type="walk")` (OSMnx v2 bbox order is `(west, south, east, north)`).
- `MultiDiGraph`, **1,671 nodes, 5,032 edges**, CRS EPSG:4326, `simplified=True`. Edges carry `length` (m), `highway`, `name`, and `geometry` (WKT) on curved segments.

### Buildings (used for 3D view) — 3D Tiles, LOD1
- Folder: `13108_koto-ku_pref_2025_citygml_1_op_bldg_3dtiles_13108_koto-ku_lod1/`
- Contains `tileset.json` + a `data/` folder of `.b3dm` tiles (215 tiles). Confirmed `feature_type = bldg:Building`.
- This came from inside the `13108_koto-ku_pref_2025_3dtiles_mvt_1_op` download. **LOD1 chosen on purpose** — flat-topped extrusions = the exact geometry the shade engine assumes, so the picture matches the math. (LOD2 / LOD2_no_texture also exist but have pitched roofs that would cast different shadows than the router assumed.)

### Files seen but NOT used (avoid confusing them for buildings)
- `data0.b3dm` → **vegetation** (`veg:PlantCover`).
- `data3/4.b3dm`, `..._wtr_3dtiles_lod1/` → **water** (`wtr:WaterBody`).
- `metadata.json` (`format: pbf`, layer `urf:Zone`) → **MVT 2D urban-planning zone** (Tokyo port harbor area). Not 3D, not buildings.
- `13108_koto-ku_pref_2025_railway.geojson` / `..._station.geojson` → **transit** (rail lines + station points). Useful later for the train-leg feature, not for shade.

### Useful download links
- Dataset page: `https://www.geospatial.jp/ckan/dataset/plateau-13108-koto-ku-2025`
- CityGML zip (direct CDN): `https://assets.cms.plateau.reearth.io/assets/ae/e2fc78-4e4a-4173-9d64-b0e02a916aee/13108_koto-ku_pref_2025_citygml_1_op.zip`
- 3D Tiles + MVT zip: `https://assets.cms.plateau.reearth.io/assets/39/d2d03d-ad63-4641-ae07-44a4f7926da4/13108_koto-ku_pref_2025_3dtiles_mvt_1_op.zip`
- API (experimental, no guaranteed uptime — don't rely on it live): `https://api.plateauview.mlit.go.jp/datacatalog/citygml/13108-latest/citygml.zip`

---

## 4. The methods (the actual maths)

**Sun position** — a self-contained NOAA-style algorithm. Input lat/lon + UTC datetime → **elevation** (° above horizon) and **azimuth** (° clockwise from North). Sanity-checked: on 2025-08-01 in Tokyo, solar noon ≈ 11:47 JST, peak elevation ≈ 72°.

**Shadow of one building** (flat-ground assumption):
- Shadow length `L = height / tan(sun_elevation)`.
- Shadow points away from the sun → direction azimuth `= sun_azimuth + 180°`.
- Translate the footprint by `(L·sin(az), L·cos(az))` in metres, then take the union of `footprint ∪ translated ∪ convex_hull(both)` = the ground shadow polygon.

**Shade fraction of a street segment:**
- Build an `STRtree` spatial index of all shadow polygons.
- For each edge: query nearby shadows, union them, intersect with the edge line, `shade = intersection.length / edge.length` (0 = full sun, 1 = full shade).
- The spatial index is what keeps it fast — only nearby buildings are unioned per edge, not all 8,000.

**Routing cost** (this is the product):
```
cool_cost(edge) = length × (1 + ALPHA × (1 − shade_fraction))
```
- A fully sunny edge costs up to `(1+ALPHA)×` its length; a fully shaded edge costs `1×`.
- `ALPHA = 3.0` currently. **`ALPHA` IS the PRD's coolness-vs-speed preference toggle** (0 = shortest route, higher = shadier/longer).
- "Shortest" route = `nx.shortest_path(weight="length")`; "coolest" = `weight="cool_cost"`.

---

## 5. Scripts & deliverables (what each file is)

| File | What it does | Output |
|---|---|---|
| `shade_prototype.py` | Synthetic block, 6 times of day — proves the sun+shadow+shade-fraction core | `shade_demo.png` |
| `real_shade.py` | Real PLATEAU buildings, placeholder path, 6 times of day | `real_shade.png` |
| `route_shade.py` | Real OSM graph + buildings: shortest vs coolest route at 14:00, before/after stats | `route_compare.png` |
| `route_times.py` | Same start/end, coolest route at 3 times (09/12/16) — route shifts with the sun | `route_times.png` |
| `heatsafe_cesium.html` | Standalone CesiumJS 1.142 3D viewer; routes baked in; sun-driven shadows; time slider | (open in browser) |
| `routes.json` | Exported shortest/coolest route coords (lon/lat) embedded into the HTML | — |

---

## 6. Results achieved (the numbers to quote)

**Single route at 14:00 (sun 56°/248°):**
- Shortest: **2,849 m, 13% in shade**
- Coolest: **3,198 m, 51% in shade**
- → +12% longer, **+38 percentage points** more shaded.

**Same start/end across the day (coolest route):**
| Time | Sun | Shortest shade | Coolest shade |
|---|---|---|---|
| 09:00 | 49°/104° | 30% | **58%** |
| 12:00 | 72°/190° | 16% | **33%** |
| 16:00 | 32°/270° | 29% | **64%** |

**Key insight (good for the pitch):** routing helps most in the morning and late afternoon when the sun is low and shadows are long. At solar noon the sun is nearly overhead, shadows are short, and *no* route choice helps much (33% ceiling). That weakness is the argument for the roadmap's **cool-off rest stops** and **arrival-time planning** — "route around heat when you can, rest through it when you can't."

---

## 7. The 3D Cesium viewer — how to run it

1. In `heatsafe_cesium.html`, set the tileset URL near the top of the `<script>`:
   ```js
   const TILESET_URL = "http://localhost:8000/<path-to>/13108_koto-ku_pref_2025_citygml_1_op_bldg_3dtiles_13108_koto-ku_lod1/tileset.json";
   ```
2. Put `heatsafe_cesium.html` in the **same folder** you serve, so the page and tiles share an origin (avoids CORS).
3. Serve that folder: `python -m http.server 8000` (leave the window open).
4. Open `http://localhost:8000/heatsafe_cesium.html` in the browser (type the URL — don't double-click the file).
5. **Tilt the camera** (Ctrl + left-drag, or middle-mouse drag) so LOD1 boxes stand up into 3D. Drag the time slider to move the sun and watch shadows sweep.

**Gotchas we already hit:**
- LOD1 buildings are *meant* to look plain (flat-topped gray boxes, no textures). That's correct, not a bug.
- The tileset folder must contain both `tileset.json` AND its `data/` subfolder (tiles are referenced as `data/dataNNN.b3dm`).
- Buildings stream progressively (near camera first) — distant tiles fill in as you move.
- Shadows in Cesium are physically true 3D shadows (can fall on other buildings), which is a *truer* model than the router's flat-ground analytic one. Expect minor visual differences — Cesium = showcase, analytic model = routing engine.

---

## 8. Known caveats / honest limitations

- **Flat-ground assumption** in the analytic shade model — shadows land on the street plane, don't climb other buildings. Fine as a pedestrian proxy; slightly optimistic in dense canyons.
- **Buildings only** — no tree/vegetation shade yet (the `veg` layer exists and street-tree shade often matters more for a walker).
- **Single-instant scoring** — shade is computed for one time, not per-leg arrival time (roadmap item).
- **Route stats** use the shortest parallel edge where OSM has multiples — minor simplification.
- **Coverage gap (the current open issue):** building tiles cover only the two meshes south of the river. The demo route's END sits near/past the northern edge of building coverage, so the north leg renders bare in 3D and was effectively scored "no shade" in routing. Not a bug — the edge of the data.

---

## 9. Concept clarifications established along the way

- The **road network** is the data substrate, not a "view." Routing produces a **GeoJSON polyline** (portable data) that any renderer (2D matplotlib/Leaflet, or 3D Cesium) can draw — switching to Cesium does NOT hide the route lines.
- Build order decided: **routing first, Cesium second** — routing is the product and the risk; Cesium is the polish layer with little new risk. (Matches the PRD's "land the core first" note.)

---

## 10. Where we left off (current state)

Everything in §1 works on real Koto-ku data. The Cesium view loads buildings + routes + shadows. **Open item:** the route extends north past the building coverage, so part of the 3D scene is bare and part of the route was scored without buildings present.

---

## 11. Next steps (prioritized)

1. **Fix coverage / consistency (quick):** either
   - pick a **start and end that both sit inside the building coverage** (the dense southern half) so route + shadows + shade numbers all line up — best for a clean pitch; or
   - download adjacent **building meshes to the north** (neighbors of `53394646/47` — likely `53394656/57`), re-run the shade pipeline with them, and extend coverage.
2. **Multi-stop itinerary (the actual feature extension):** wrap the per-leg router in the 2–3-stop ordering search — enumerate all visit orders (≤ 3! = 6), plan each leg with this engine, score the whole itinerary, pick the lowest-cost order. This is the headline feature in the PRD.
3. **Cool-off rest stops:** insert/suggest a cooling shelter when a leg's continuous sun exposure exceeds a threshold (needs the cooling-shelter open dataset).
4. **Optional polish:**
   - Live re-routing: a small backend so the Cesium time slider actually re-runs the router and redraws the coolest line as the sun moves.
   - Add **vegetation/tree shade** as a second shade layer (`veg` PLATEAU data).
   - Surface **ALPHA** as a UI coolness/speed slider.
   - Train-leg / crowding feature using the railway + station GeoJSON already on hand.

---

## 12. Quick reference — re-running the pipeline from scratch

1. Parse buildings: read both `*_bldg_6697_op.gml`, extract `measuredHeight` + `lod0RoofEdge`, reproject 6697→6677.
2. Load `koto_walk.graphml`, reproject node/edge geometry to 6677.
3. Pick a time → sun elevation/azimuth.
4. Build shadows for all buildings, index with STRtree.
5. Score every edge's shade fraction; set `cool_cost` with chosen `ALPHA`.
6. `nx.shortest_path` twice (length vs cool_cost); compare length + mean shade.
7. For 3D: export routes to lon/lat, drop into `heatsafe_cesium.html`, serve LOD1 tileset locally.

*(All parameters — date, time(s), ALPHA, start/end node selection — are at the top of the relevant scripts.)*
