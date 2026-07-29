import json
import math
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np
from osgeo import gdal, osr


STAC_SEARCH = "https://earth-search.aws.element84.com/v1/search"
COLLECTION = "sentinel-2-l2a"
REFLECTANCE_BANDS = ("red", "nir", "swir16", "swir22")
CLOUD_CLASSES = (0, 1, 3, 8, 9, 10, 11)

gdal.UseExceptions()
gdal.SetConfigOption("GDAL_HTTP_MULTIRANGE", "YES")
gdal.SetConfigOption("GDAL_HTTP_MERGE_CONSECUTIVE_RANGES", "YES")
gdal.SetConfigOption("CPL_VSIL_CURL_ALLOWED_EXTENSIONS", ".tif,.TIF")


def stac_search(bbox_wgs84, start_date, end_date, max_cloud=50, limit=50):
    start = datetime.strptime(str(start_date)[:10], "%Y-%m-%d").date()
    end = datetime.strptime(str(end_date)[:10], "%Y-%m-%d").date()
    if end <= start:
        end = start + timedelta(days=1)
    interval = f"{start.isoformat()}T00:00:00Z/{end.isoformat()}T23:59:59Z"
    payload = {
        "collections": [COLLECTION],
        "bbox": list(bbox_wgs84),
        "datetime": interval,
        "limit": limit,
        "query": {"eo:cloud_cover": {"lte": max_cloud}},
    }
    request = urllib.request.Request(
        STAC_SEARCH,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "User-Agent": "QGIS-IncendiosCarto/1.0"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            result = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        try:
            detail = exc.read().decode("utf-8", errors="replace")
        except Exception:
            detail = "sin detalle del servidor"
        raise RuntimeError(
            f"Earth Search respondió HTTP {exc.code}. Intervalo: {interval}. "
            f"Detalle: {detail[:800]}"
        ) from exc
    items = result.get("features", [])
    items.sort(key=lambda item: float(item.get("properties", {}).get("eo:cloud_cover", 100)))
    return items


def scene_windows(fire_date, bbox_wgs84, max_cloud, scenes_per_period=5):
    if isinstance(fire_date, str):
        fire_date = datetime.strptime(fire_date[:10], "%Y-%m-%d").date()
    pre_start = fire_date - timedelta(days=70)
    pre_end = fire_date - timedelta(days=10)
    post_start = fire_date
    post_end = min(date.today(), fire_date + timedelta(days=35))
    pre = stac_search(bbox_wgs84, pre_start.isoformat(), pre_end.isoformat(), max_cloud)
    post = stac_search(bbox_wgs84, post_start.isoformat(), post_end.isoformat(), max_cloud)
    if not pre:
        raise RuntimeError("No se encontraron escenas Sentinel-2 preincendio.")
    if not post:
        raise RuntimeError("No se encontraron escenas Sentinel-2 posteriores al incendio.")
    return (
        _select_for_coverage(pre, scenes_per_period, bbox_wgs84),
        _select_for_coverage(post, scenes_per_period, bbox_wgs84),
    )


def _point_in_ring(x, y, ring):
    inside = False
    previous = ring[-1]
    for current in ring:
        x1, y1 = previous[:2]
        x2, y2 = current[:2]
        if ((y1 > y) != (y2 > y)) and x < (x2 - x1) * (y - y1) / ((y2 - y1) or 1e-20) + x1:
            inside = not inside
        previous = current
    return inside


def _point_in_geometry(x, y, geometry):
    if not geometry:
        return False
    coordinates = geometry.get("coordinates", [])
    polygons = [coordinates] if geometry.get("type") == "Polygon" else coordinates
    for polygon in polygons:
        if not polygon or not _point_in_ring(x, y, polygon[0]):
            continue
        if not any(_point_in_ring(x, y, hole) for hole in polygon[1:]):
            return True
    return False


def _coverage_samples(bbox, grid_size=7):
    xmin, ymin, xmax, ymax = bbox
    return [
        (xmin + (x + 0.5) * (xmax - xmin) / grid_size,
         ymin + (y + 0.5) * (ymax - ymin) / grid_size)
        for y in range(grid_size) for x in range(grid_size)
    ]


def _select_for_coverage(items, requested, bbox):
    """Selección voraz que prioriza cubrir el AOI, no solo menor nubosidad."""
    required = {"red", "nir", "swir16", "swir22", "scl"}
    candidates = [item for item in items if required.issubset(item.get("assets", {}))]
    samples = _coverage_samples(bbox)
    sample_sets = {
        item.get("id", str(index)): {
            sample_index for sample_index, (x, y) in enumerate(samples)
            if _point_in_geometry(x, y, item.get("geometry"))
        }
        for index, item in enumerate(candidates)
    }
    selected = []
    covered = set()
    remaining = list(candidates)
    target_count = max(1, int(requested))
    hard_limit = max(target_count, 8)
    while remaining and len(selected) < hard_limit:
        def score(item):
            item_id = item.get("id", "")
            new_pixels = len(sample_sets.get(item_id, set()) - covered)
            cloud = float(item.get("properties", {}).get("eo:cloud_cover", 100))
            # La cobertura nueva domina; la nubosidad desempata.
            return new_pixels * 1000 - cloud
        best = max(remaining, key=score)
        remaining.remove(best)
        selected.append(best)
        covered.update(sample_sets.get(best.get("id", ""), set()))
        coverage = len(covered) / max(len(samples), 1)
        if coverage >= 0.98 and len(selected) >= target_count:
            break
    if not selected:
        raise RuntimeError("Las escenas encontradas no contienen los activos Sentinel-2 requeridos.")
    return selected


def _vsicurl(href):
    return f"/vsicurl/{href}" if href.startswith("http") else href


def _warp_asset(item, asset_key, bounds, target_crs, resolution=20):
    asset = item["assets"][asset_key]
    href = _vsicurl(asset["href"])
    resampling = "near" if asset_key == "scl" else "bilinear"
    dataset = gdal.Warp(
        "",
        href,
        format="MEM",
        outputBounds=bounds,
        outputBoundsSRS=target_crs,
        dstSRS=target_crs,
        xRes=resolution,
        yRes=resolution,
        resampleAlg=resampling,
        multithread=True,
        warpOptions=["NUM_THREADS=ALL_CPUS"],
        errorThreshold=0,
    )
    if dataset is None:
        raise RuntimeError(f"GDAL no pudo leer el activo {asset_key} de {item.get('id')}.")
    array = dataset.GetRasterBand(1).ReadAsArray()
    transform = dataset.GetGeoTransform()
    projection = dataset.GetProjection()
    if asset_key != "scl":
        raster_meta = asset.get("raster:bands", [{}])[0]
        scale = float(raster_meta.get("scale", 0.0001))
        offset = float(raster_meta.get("offset", 0.0))
        array = array.astype("float32") * scale + offset
    return array, transform, projection


def composite(items, bounds, target_crs, progress=None):
    """Mediana multifecha con máscara SCL para reducir nubes y ruido temporal."""
    stacks = {key: [] for key in REFLECTANCE_BANDS}
    transform = projection = None
    for index, item in enumerate(items, start=1):
        if progress:
            progress(f"Leyendo escena {index}/{len(items)}: {item.get('id', '')}")
        scl, transform, projection = _warp_asset(item, "scl", bounds, target_crs)
        valid = ~np.isin(scl.astype("uint8"), CLOUD_CLASSES)
        for key in REFLECTANCE_BANDS:
            array, transform, projection = _warp_asset(item, key, bounds, target_crs)
            array = np.where(valid & np.isfinite(array) & (array > 0), array, np.nan)
            stacks[key].append(array.astype("float32"))
    result = {}
    for key, arrays in stacks.items():
        with np.errstate(all="ignore"):
            result[key] = np.nanmedian(np.stack(arrays), axis=0).astype("float32")
    result["valid"] = np.isfinite(result["nir"]) & np.isfinite(result["swir22"])
    return result, transform, projection


def download_pre_post(fire_date, bbox_wgs84, bounds_utm, target_crs, max_cloud=50,
                      scenes_per_period=5, progress=None):
    pre_items, post_items = scene_windows(
        fire_date, bbox_wgs84, max_cloud, scenes_per_period=scenes_per_period
    )
    if progress:
        progress(f"Composición preincendio con {len(pre_items)} escenas")
    pre, transform, projection = composite(pre_items, bounds_utm, target_crs, progress)
    if progress:
        progress(f"Composición postincendio con {len(post_items)} escenas")
    post, transform, projection = composite(post_items, bounds_utm, target_crs, progress)
    pre_coverage = float(np.mean(pre["valid"]))
    post_coverage = float(np.mean(post["valid"]))
    joint_coverage = float(np.mean(pre["valid"] & post["valid"]))
    metadata = {
        "pre_dates": ", ".join(item["properties"]["datetime"][:10] for item in pre_items),
        "post_dates": ", ".join(item["properties"]["datetime"][:10] for item in post_items),
        "post_cloud": min(float(i["properties"].get("eo:cloud_cover", 100)) for i in post_items),
        "collection": COLLECTION,
        "pre_coverage": pre_coverage,
        "post_coverage": post_coverage,
        "joint_coverage": joint_coverage,
    }
    return pre, post, transform, projection, metadata


def write_false_color(path, post, transform, projection):
    """GeoTIFF RGB B12/B11/B4, en ese orden."""
    path = str(path)
    rows, cols = post["red"].shape
    driver = gdal.GetDriverByName("GTiff")
    ds = driver.Create(
        path, cols, rows, 3, gdal.GDT_Float32,
        options=["TILED=YES", "COMPRESS=DEFLATE", "PREDICTOR=3", "BIGTIFF=IF_SAFER"],
    )
    ds.SetGeoTransform(transform)
    ds.SetProjection(projection)
    for index, key in enumerate(("swir22", "swir16", "red"), start=1):
        values = np.where(np.isfinite(post[key]), post[key], -9999).astype("float32")
        band = ds.GetRasterBand(index)
        band.WriteArray(values)
        band.SetNoDataValue(-9999)
        band.SetDescription({"swir22": "B12", "swir16": "B11", "red": "B4"}[key])
    ds.SetMetadataItem("COMPOSITE", "Sentinel-2 L2A B12/B11/B4")
    ds.FlushCache()
    ds = None
    return path
