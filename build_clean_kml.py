"""Build a clean, layered, georeferenced KML from CONTOUR_KHANAPUR.dxf."""

import math
import subprocess
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape

DXF_PATH = "/Users/vivek/.gemini/antigravity/scratch/contour_khanapur/CONTOUR_KHANAPUR.dxf"
TEMP_GML = "/Users/vivek/.gemini/antigravity/scratch/contour_khanapur/filtered_raw.gml"
OUT_KML = "/Users/vivek/.gemini/antigravity/scratch/contour_khanapur/CONTOUR_KHANAPUR_georeferenced.kml"
OUT_KML_CLEAN = "/Users/vivek/.gemini/antigravity/scratch/contour_khanapur/CONTOUR_KHANAPUR_clean.kml"

# Matched CAD landmarks (from CONTOUR_KHANAPUR.dxf):
#   MANDIR rectangle center: (1864.94, 1974.30)
#   WELL circle center:      (2337.67, 2075.62)
CAD_MANDIR = (1864.94, 1974.30)
CAD_WELL = (2337.67, 2075.62)

# Matched Google Maps Satellite WGS84 landmarks (Mohjai Temple & circular dug well):
#   Mohjai Temple: 17.950583 N, 73.939282 E -> UTM 43N (387673.14, 1985038.73)
#   Circular Well: 17.952384 N, 73.943319 E -> UTM 43N (388101.82, 1985235.57)
UTM_MANDIR = (387673.14, 1985038.73)
UTM_WELL = (388101.82, 1985235.57)

ANG_CAD = math.atan2(CAD_WELL[1] - CAD_MANDIR[1], CAD_WELL[0] - CAD_MANDIR[0])
ANG_UTM = math.atan2(UTM_WELL[1] - UTM_MANDIR[1], UTM_WELL[0] - UTM_MANDIR[0])
ROT_RAD = ANG_UTM - ANG_CAD
COS_R = math.cos(ROT_RAD)
SIN_R = math.sin(ROT_RAD)


def local_to_utm(x, y):
    """Rigid 2D rotation + translation anchored at WELL center (scale = 1.0)."""
    dx = x - CAD_WELL[0]
    dy = y - CAD_WELL[1]
    return (
        UTM_WELL[0] + dx * COS_R - dy * SIN_R,
        UTM_WELL[1] + dx * SIN_R + dy * COS_R,
    )
import os

if not os.path.exists(TEMP_GML):
    subprocess.run(
        [
            "ogr2ogr",
            "-f",
            "GML",
            TEMP_GML,
            DXF_PATH,
            "-where",
            "Layer IN ('ESBoundary','ESMajor','ESMinor','POINTS','0')",
        ],
        check=True,
    )

tree = ET.parse(TEMP_GML)
root = tree.getroot()

# Collect all features from GML
features = []
all_pts_to_transform = []


def parse_pos_list(text):
    nums = [float(x) for x in text.strip().split()]
    # GML 2D vs 3D: check srsDimension or count
    return nums


for member in root.iter():
    if member.tag.endswith("entities"):
        layer = ""
        text_val = ""
        geom_elem = None
        for child in member:
            tag = child.tag.split("}")[-1]
            if tag == "Layer":
                layer = (child.text or "").strip()
            elif tag == "Text":
                text_val = (child.text or "").strip()
            elif tag == "geometryProperty":
                geom_elem = child

        if geom_elem is None:
            continue

        # Find geometries inside geometryProperty
        def extract_geoms(elem):
            results = []
            for sub in elem:
                stag = sub.tag.split("}")[-1]
                if stag == "Point":
                    pos = next((n for n in sub.iter() if n.tag.split("}")[-1] == "pos"), None)
                    if pos is not None and pos.text:
                        dim = int(pos.attrib.get("srsDimension", sub.attrib.get("srsDimension", "2")))
                        vals = [float(v) for v in pos.text.strip().split()]
                        if dim == 2 and len(vals) >= 2:
                            results.append(("Point", [(vals[0], vals[1], 0.0)]))
                        elif len(vals) >= 3:
                            results.append(("Point", [(vals[0], vals[1], vals[2])]))
                elif stag == "LineString":
                    pl = next((n for n in sub.iter() if n.tag.split("}")[-1] == "posList"), None)
                    if pl is not None and pl.text:
                        dim = int(pl.attrib.get("srsDimension", sub.attrib.get("srsDimension", "2")))
                        vals = [float(v) for v in pl.text.strip().split()]
                        pts = []
                        for i in range(0, len(vals) - dim + 1, dim):
                            x, y = vals[i], vals[i + 1]
                            z = vals[i + 2] if dim >= 3 else 0.0
                            pts.append((x, y, z))
                        if pts:
                            results.append(("LineString", pts))
                else:
                    results.extend(extract_geoms(sub))
            return results

        geoms = extract_geoms(geom_elem)
        for gtype, pts in geoms:
            if not pts:
                continue
            # Filter out the duplicate shifted layout (X > 2720) and out-of-bounds below Y=1800
            x0, y0, _ = pts[0]
            if x0 > 2720 or y0 < 1800 or y0 > 2500:
                continue
            # Filter out the legend table box lines/text at bottom-right (X > 2575 and Y < 2060)
            if layer in ("POINTS", "0") and x0 > 2575 and y0 < 2060:
                continue
            features.append((layer, text_val, gtype, pts))


print(f"Filtered main-plot features: {len(features)}")

# Batch transform all points using rigid 2D alignment -> UTM 43N -> WGS84
coords_input = []
for _, _, _, pts in features:
    for x, y, z in pts:
        ux, uy = local_to_utm(x, y)
        coords_input.append(f"{ux:.6f} {uy:.6f} {z:.3f}")

proc = subprocess.run(
    ["gdaltransform", "-s_srs", "EPSG:32643", "-t_srs", "EPSG:4326"],
    input="\n".join(coords_input) + "\n",
    text=True,
    capture_output=True,
    check=True,
)
transformed_lines = [l.strip() for l in proc.stdout.splitlines() if l.strip()]
assert len(transformed_lines) == len(coords_input), (
    f"Mismatch: {len(transformed_lines)} vs {len(coords_input)}"
)

transformed_pts = []
for line in transformed_lines:
    parts = line.split()
    transformed_pts.append((float(parts[0]), float(parts[1]), float(parts[2])))

# Map transformed points back to features
idx = 0
t_features = []
for layer, text_val, gtype, pts in features:
    n = len(pts)
    t_pts = transformed_pts[idx : idx + n]
    idx += n
    t_features.append((layer, text_val, gtype, t_pts))

# Organize into folders
folders = {
    "Boundary": [],
    "Major Contours": [],
    "Minor Contours": [],
    "Roads & Site Lines": [],
    "Key Landmarks": [],
}

KEEP_LABELS = {
    "MANDIR",
    "WELL",
    "ROAD",
    "ADJ FOREST",
    "ADJ SHIV KENJAL",
    "ADJ .G.N.951",
    "GATT NO -592",
}

for layer, text_val, gtype, t_pts in t_features:
    if layer == "ESBoundary" and gtype == "LineString":
        folders["Boundary"].append(("Gatt No. 592 Boundary", "boundaryStyle", "LineString", t_pts))
    elif layer == "ESMajor" and gtype == "LineString":
        elev = round(t_pts[0][2], 2)
        name = f"Major Contour ({elev:g} m)" if elev != 0 else "Major Contour"
        folders["Major Contours"].append((name, "majorStyle", "LineString", t_pts))
    elif layer == "ESMinor" and gtype == "LineString":
        elev = round(t_pts[0][2], 2)
        name = f"Minor Contour ({elev:g} m)" if elev != 0 else "Minor Contour"
        folders["Minor Contours"].append((name, "minorStyle", "LineString", t_pts))
    elif layer in ("POINTS", "0"):
        if gtype == "LineString":
            # Skip outer page border box (touches near X<1810 or Y>2470)
            folders["Roads & Site Lines"].append(("Site Feature / Road", "roadStyle", "LineString", t_pts))
        elif gtype == "Point":
            clean_txt = " ".join(text_val.split())
            if clean_txt in KEEP_LABELS:
                folders["Key Landmarks"].append((clean_txt, "pinStyle", "Point", t_pts))

for k, v in folders.items():
    print(f"  Folder '{k}': {len(v)} items")

# Write clean KML
kml_parts = [
    '<?xml version="1.0" encoding="UTF-8"?>',
    '<kml xmlns="http://www.opengis.net/kml/2.2">',
    "<Document>",
    "  <name>CONTOUR KHANAPUR (Gatt No. 592, Wai, Satara)</name>",
    "  <description>Converted from CONTOUR KHANAPUR.DWG and matched via satellite landmarks (Mohjai Temple / Mandir, Circular Dug Well, and Khanapur-Kenjal ridge terrain) in EPSG:4326.</description>",
    '  <Style id="boundaryStyle"><LineStyle><color>ff0000ff</color><width>3</width></LineStyle></Style>',
    '  <Style id="majorStyle"><LineStyle><color>ff2a4a8b</color><width>2</width></LineStyle></Style>',
    '  <Style id="minorStyle"><LineStyle><color>996688aa</color><width>1</width></LineStyle></Style>',
    '  <Style id="roadStyle"><LineStyle><color>ffff8800</color><width>2</width></LineStyle></Style>',
    '  <Style id="pinStyle"><IconStyle><scale>1.0</scale><Icon><href>http://maps.google.com/mapfiles/kml/paddle/ylw-circle.png</href></Icon></IconStyle></Style>',
]

for fname, items in folders.items():
    kml_parts.append(f"  <Folder><name>{escape(fname)}</name>")
    for name, style_id, gtype, pts in items:
        kml_parts.append("    <Placemark>")
        kml_parts.append(f"      <name>{escape(name)}</name>")
        kml_parts.append(f"      <styleUrl>#{style_id}</styleUrl>")
        if gtype == "Point":
            lon, lat, z = pts[0]
            kml_parts.append(f"      <Point><coordinates>{lon:.7f},{lat:.7f},0</coordinates></Point>")
        else:
            coord_str = " ".join(f"{lon:.7f},{lat:.7f},0" for lon, lat, _ in pts)
            kml_parts.append(f"      <LineString><tessellate>1</tessellate><coordinates>{coord_str}</coordinates></LineString>")
        kml_parts.append("    </Placemark>")
    kml_parts.append("  </Folder>")

kml_parts.append("</Document>")
kml_parts.append("</kml>")

kml_text = "\n".join(kml_parts)
for path in (OUT_KML, OUT_KML_CLEAN):
    with open(path, "w", encoding="utf-8") as f:
        f.write(kml_text)
    print("Wrote", path)
