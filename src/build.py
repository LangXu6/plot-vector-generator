# -*- coding: utf-8 -*-
"""Business logic: normalise input points, project, and build the file set."""
import math

import geo
import shpio

GEO_LIMIT = 1000.0          # |value| above this cannot be a lon/lat


def detect_mode(points):
    """'geo' when every value looks like a degree, otherwise 'proj'."""
    if not points:
        return "geo"
    return "proj" if max(abs(v) for p in points for v in p) > GEO_LIMIT else "geo"


def detect_order(points):
    """Return 'EN' (easting,northing) or 'NE' (northing,easting)."""
    east_vals = [v for p in points for v in p if abs(v) > 1e6]
    if not east_vals:
        return "EN"
    # Zone-prefixed easting (e.g. 39 5xx xxx) is always far larger than a northing.
    if east_vals and max(abs(v) for p in points for v in p) >= 1e7:
        big = 1 if abs(points[0][1]) >= 1e7 else 0
        return "NE" if big == 1 else "EN"
    # No prefix: easting sits between 100 km and 1000 km.
    a, b = points[0]
    a_east = 1e5 < abs(a) < 1e6
    b_east = 1e5 < abs(b) < 1e6
    if a_east and not b_east:
        return "EN"
    if b_east and not a_east:
        return "NE"
    return "EN"


def detect_order_majority(points):
    """Vote over several vertices, more robust than looking at the first only."""
    votes = {"EN": 0, "NE": 0}
    for p in points[:50]:
        a, b = p
        if abs(a) >= 1e7 and abs(b) < 1e7:
            votes["EN"] += 1
        elif abs(b) >= 1e7 and abs(a) < 1e7:
            votes["NE"] += 1
        elif 1e5 < abs(a) < 1e6 and abs(b) > 1.5e6:
            votes["EN"] += 1
        elif 1e5 < abs(b) < 1e6 and abs(a) > 1.5e6:
            votes["NE"] += 1
    if votes["EN"] == votes["NE"] == 0:
        return "EN"
    return "EN" if votes["EN"] >= votes["NE"] else "NE"


def swap_to_xy(points, order):
    if order == "NE":
        return [(p[1], p[0]) for p in points]
    return [(p[0], p[1]) for p in points]


def strip_zone_prefix(points):
    """处理「带号 + 东坐标」写法，如 39500000.000 → 500000.000。

    省系统模板里 Y 列写作 DHxxxxxx.xxx，DH 是带号（39），
    实际东坐标只有后 6 位。返回 (清理后的点, 带号或 None)。
    """
    zone = None
    for p in points:
        for v in p:
            if abs(v) >= 1e7:
                z = int(abs(v) // 1e6)
                rest = abs(v) - z * 1e6
                if 1 <= z <= 60 and 0 <= rest <= 1e6:
                    zone = z
                    break
        if zone is not None:
            break
    if zone is None:
        return [(p[0], p[1]) for p in points], None

    out = []
    for p in points:
        q = []
        for v in p:
            if abs(v) >= 1e7:
                z = int(abs(v) // 1e6)
                rest = abs(v) - z * 1e6
                if 1 <= z <= 60 and 0 <= rest <= 1e6:
                    v = rest if v >= 0 else -rest
            q.append(v)
        out.append((q[0], q[1]))
    return out, zone


def geo_to_xy(points, lon_first=True):
    """lon/lat -> (lon, lat) pairs used for projection."""
    if lon_first:
        return [(p[0], p[1]) for p in points]
    return [(p[1], p[0]) for p in points]


def looks_lon_lat_swapped(points):
    """True when column 1 is clearly a latitude (|v|<=90) and column 2 a longitude."""
    if not points:
        return False
    a = max(abs(p[0]) for p in points)
    b = max(abs(p[1]) for p in points)
    return a <= 90.0 and b > 90.0


def project_points(points, ell_key, width, zone, prefix, auto_zone=True):
    """Project lon/lat degrees to Gauss-Kruger metres."""
    if auto_zone and zone is None:
        lon = sum(p[0] for p in points) / len(points)
        _, zone, cm = geo.make_projection(ell_key, lon, width, None, prefix)
    else:
        cm = geo.central_meridian(zone, width)
    proj, zone, cm = geo.make_projection(ell_key, 0, width, zone, prefix)
    return [proj.forward(lon, lat) for lon, lat in points], proj, zone, cm


def self_intersects(ring):
    """Simple O(n^2) check for a self-intersecting ring (n is small here)."""
    n = len(ring)
    if n < 4:
        return False

    def orient(a, b, c):
        v = (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
        return 0 if abs(v) < 1e-12 else (1 if v > 0 else -1)

    def on_seg(a, b, c):
        return (min(a[0], b[0]) - 1e-9 <= c[0] <= max(a[0], b[0]) + 1e-9 and
                min(a[1], b[1]) - 1e-9 <= c[1] <= max(a[1], b[1]) + 1e-9)

    def inter(p1, p2, p3, p4):
        o1, o2 = orient(p1, p2, p3), orient(p1, p2, p4)
        o3, o4 = orient(p3, p4, p1), orient(p3, p4, p2)
        if o1 != o2 and o3 != o4:
            return True
        if o1 == 0 and on_seg(p1, p2, p3):
            return True
        if o2 == 0 and on_seg(p1, p2, p4):
            return True
        if o3 == 0 and on_seg(p3, p4, p1):
            return True
        if o4 == 0 and on_seg(p3, p4, p2):
            return True
        return False

    for i in range(n):
        a1, a2 = ring[i], ring[(i + 1) % n]
        for j in range(i + 1, n):
            if j == i or (j + 1) % n == i or j == (i + 1) % n:
                continue
            b1, b2 = ring[j], ring[(j + 1) % n]
            if inter(a1, a2, b1, b2):
                return True
    return False


def build(out_dir, basename, raw_points, *, mode, ell_key="CGCS2000", width=3,
          zone=None, prefix=True, order="EN", attrs=None,
          close_duplicate=True, write_metadata=True, make_zip=True):
    """Full pipeline. Returns a report dict."""
    if len(raw_points) < 3:
        raise ValueError("坐标点不足 3 个（当前 %d 个）" % len(raw_points))

    notes = []
    if mode == "geo":
        pts = geo_to_xy(raw_points, lon_first=True)
        if looks_lon_lat_swapped(pts):
            pts = [(b, a) for a, b in pts]
            notes.append("检测到经纬度列顺序为「纬度,经度」，已自动交换")
        xs = [p[0] for p in pts]
        if min(xs) < 70 or max(xs) > 140:
            raise ValueError("经度超出中国范围（70°~140°），请检查输入")
        projected, proj, zone, cm = project_points(pts, ell_key, width, zone, prefix)
        notes.append("已按 中央经线 %g° 投影" % cm)
        order_text = "经纬度"
    else:
        pts_in, zdet = strip_zone_prefix(raw_points)
        if zdet is not None:
            if zone is None:
                zone = zdet
            elif int(zone) != zdet:
                notes.append("Y 列自带带号 %d，已按数据生成（原界面带号 %s）" % (zdet, zone))
                zone = zdet
            notes.append("Y 列带号前缀已剥离（%dxxxxxx → xxxxxx）" % zdet)
        projected = swap_to_xy(pts_in, order)
        cm = geo.central_meridian(zone, width) if zone else None
        order_text = "平面坐标（%s）" % ("北,东" if order == "NE" else "东,北")

    record = dict(attrs or {})
    wkt = geo.prj_wkt(ell_key, width, zone, prefix, cm)
    epsg = geo.epsg_code(ell_key, width, zone, prefix)

    info = shpio.write_shapefile(
        out_dir, basename, [projected], shpio.DEFAULT_FIELDS, [record], wkt, epsg,
        close_duplicate=close_duplicate, write_metadata=write_metadata,
        make_zip=make_zip)

    ring = info["ring"]
    if self_intersects(shpio.clean_ring(projected, close_duplicate=False)):
        notes.append("⚠ 边界线存在自相交，建议检查点位顺序")

    return {
        "points_in": len(raw_points),
        "points_out": len(ring),
        "area": info["area"],
        "length": info["length"],
        "bbox": info["bbox"],
        "files": info["files"],
        "zip": info["zip"],
        "zone": zone,
        "cm": cm,
        "epsg": epsg,
        "wkt": wkt,
        "mode": order_text,
        "notes": notes,
    }


def _safe_name(text, fallback="地块"):
    name = "".join(ch for ch in str(text or "") if ch not in '\\/:*?"<>|').strip()
    return name or fallback


def _plot_report(i, plot, info, index=None, base=""):
    """把一次写入结果整理成单地块报告。"""
    k = i if index is None else index
    return {
        "index": i + 1,
        "name": plot.get("name") or "地块%d" % (i + 1),
        "base": base,
        "points": len(plot["points"]),
        "vertices": len(info["rings"][k]) if info.get("rings") else 0,
        "area": info["areas"][k] if info.get("areas") else 0.0,
        "length": info["lengths"][k] if info.get("lengths") else 0.0,
        "note": "",
    }


def build_multi(out_dir, basename, plots, *, mode, ell_key="CGCS2000", width=3,
                zone=None, prefix=True, order="EN", split=False,
                close_duplicate=True, write_metadata=True, make_zip=True):
    """多地块管线：统一投影，合成一个多要素文件，或拆成每块一套。

    plots: [{"name": 工作表名, "points": [(v1, v2), ...], "attrs": {...}}]
    split=False → basename 一套；True → 每块按 DKDM/表名各自一套。
    """
    if not plots:
        raise ValueError("没有可生成的地块")
    for i, pl in enumerate(plots):
        if len(pl["points"]) < 3:
            raise ValueError("第 %d 个地块（%s）顶点不足 3 个" % (
                i + 1, pl.get("name") or "未命名"))
    if sum(len(pl["points"]) for pl in plots) < 3:
        raise ValueError("坐标点不足 3 个")

    notes = []
    if mode == "geo":
        proj, zone, cm = geo.make_projection(ell_key, 0, width, zone, prefix)
        projected = []
        swapped = False
        for pl in plots:
            pts = geo_to_xy(pl["points"], lon_first=True)
            if looks_lon_lat_swapped(pts):
                pts = [(b, a) for a, b in pts]
                swapped = True
            projected.append([proj.forward(lon, lat) for lon, lat in pts])
        if swapped:
            notes.append("检测到经纬度列顺序为「纬度,经度」，已自动交换")
        notes.append("已按 中央经线 %g° 投影" % cm)
        order_text = "经纬度"
    else:
        stripped = [strip_zone_prefix(pl["points"]) for pl in plots]
        zdet = next((z for _, z in stripped if z is not None), None)
        if zdet is not None:
            if zone is None or int(zone) != zdet:
                if zone is not None:
                    notes.append("Y 列自带带号 %d，已按数据生成（原界面带号 %s）" % (zdet, zone))
                zone = zdet
            notes.append("Y 列带号前缀已剥离（%dxxxxxx → xxxxxx）" % zdet)
        cm = geo.central_meridian(zone, width) if zone else None
        projected = [swap_to_xy(pts, order) for pts, _ in stripped]
        order_text = "平面坐标（%s）" % ("北,东" if order == "NE" else "东,北")

    wkt = geo.prj_wkt(ell_key, width, zone, prefix, cm)
    epsg = geo.epsg_code(ell_key, width, zone, prefix)
    if zone is not None:
        for pl in plots:
            pl["attrs"]["DH"] = str(zone)

    reports, files, zips = [], [], []
    if split:
        used = set()
        for i, (pl, pts) in enumerate(zip(plots, projected)):
            base = _safe_name(pl["attrs"].get("DKDM") or pl.get("name"),
                              "地块%d" % (i + 1))
            stem, n = base, 1
            while stem in used:
                n += 1
                stem = "%s_%d" % (base, n)
            used.add(stem)
            info = shpio.write_shapefile(
                out_dir, stem, [pts], shpio.DEFAULT_FIELDS, [pl["attrs"]], wkt, epsg,
                close_duplicate=close_duplicate, write_metadata=write_metadata,
                make_zip=make_zip)
            files.extend(info["files"])
            if info["zip"]:
                zips.append(info["zip"])
            reports.append(_plot_report(i, pl, info, index=0, base=stem))
    else:
        info = shpio.write_shapefile(
            out_dir, basename, projected, shpio.DEFAULT_FIELDS,
            [pl["attrs"] for pl in plots], wkt, epsg,
            close_duplicate=close_duplicate, write_metadata=write_metadata,
            make_zip=make_zip)
        files = list(info["files"])
        if info["zip"]:
            zips.append(info["zip"])
        for i, pl in enumerate(plots):
            reports.append(_plot_report(i, pl, info, index=i, base=basename))

    for rep, pts in zip(reports, projected):
        try:
            if self_intersects(shpio.clean_ring(pts, close_duplicate=False)):
                rep["note"] = "边界线存在自相交，建议检查点位顺序"
        except ValueError:
            pass

    return {
        "plots": reports,
        "files": files,
        "zips": zips,
        "count": len(plots),
        "zone": zone,
        "cm": cm,
        "epsg": epsg,
        "wkt": wkt,
        "mode": order_text,
        "notes": notes,
        "split": split,
        "basename": basename,
    }
