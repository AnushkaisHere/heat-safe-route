import re

files = {
    "64509": r"c:\Users\manda\Downloads\Everything Heat Routing\13108_koto-ku_pref_2025_citygml_1_op\udx\bldg\53394645_bldg_6697_op.gml",
    "64340": r"c:\Users\manda\Downloads\Everything Heat Routing\13108_koto-ku_pref_2025_citygml_1_op\udx\bldg\53394646_bldg_6697_op.gml",
}

for bld_id, fpath in files.items():
    search = f"13108-bldg-{bld_id}"
    with open(fpath, encoding="utf-8") as f:
        text = f.read()
    idx = text.index(search)
    start = text.rfind("<bldg:lod0RoofEdge>", 0, idx)
    end = text.index("</bldg:lod0RoofEdge>", start)
    chunk = text[start:end]
    m = re.search(r"<gml:posList>(.*?)</gml:posList>", chunk, re.DOTALL)
    if m:
        coords = list(map(float, m.group(1).split()))
        lats = coords[0::3]
        lons = coords[1::3]
        clat = sum(lats) / len(lats)
        clon = sum(lons) / len(lons)
        print(f"bldg-{bld_id}: centroid lat={clat:.7f}, lon={clon:.7f}")
    else:
        print(f"bldg-{bld_id}: no posList found")
