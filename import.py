import osmnx as ox

# OSMnx v2 bbox order:
# (west, south, east, north)
bbox = (139.8247, 35.6996, 139.8503, 35.7084)

G = ox.graph_from_bbox(bbox, network_type="walk")

ox.save_graphml(G, "koto_walk.graphml")

print("Done!")