# -*- coding: utf-8 -*-
"""Minimal, dependency-free ESRI Shapefile (polygon) writer.

Produces .shp / .shx / .dbf / .prj / .cpg (+ optional .shp.xml) that match the
layout ArcGIS 10.x writes, so upload portals accept them unchanged.
"""
import datetime
import math
import os
import struct
import zipfile


def signed_area(points):
    """Shoelace area. >0 = counter-clockwise, <0 = clockwise."""
    s = 0.0
    n = len(points)
    for i in range(n):
        x1, y1 = points[i]
        x2, y2 = points[(i + 1) % n]
        s += x1 * y2 - x2 * y1
    return s / 2.0


def ring_length(points):
    n = len(points)
    return sum(math.hypot(points[i][0] - points[(i + 1) % n][0],
                          points[i][1] - points[(i + 1) % n][1]) for i in range(n))


def clean_ring(points, close_duplicate=False):
    """Deduplicate consecutive points, orient clockwise, optionally close."""
    pts = []
    for p in points:
        if not pts or abs(pts[-1][0] - p[0]) > 1e-9 or abs(pts[-1][1] - p[1]) > 1e-9:
            pts.append((float(p[0]), float(p[1])))
    while len(pts) > 1 and abs(pts[0][0] - pts[-1][0]) < 1e-9 and abs(pts[0][1] - pts[-1][1]) < 1e-9:
        pts.pop()
    if len(pts) < 3:
        raise ValueError("有效顶点少于 3 个，无法构成面")
    if signed_area(pts) > 0:          # counter-clockwise -> reverse to clockwise
        pts.reverse()
    if close_duplicate:
        pts = pts + [pts[0]]
    return pts


def _write_shp(path, rings, shape_type=5):
    xs = [p[0] for r in rings for p in r]
    ys = [p[1] for r in rings for p in r]
    xmin, xmax, ymin, ymax = min(xs), max(xs), min(ys), max(ys)

    records = []
    for ring in rings:
        body = struct.pack("<i", shape_type)
        rx = [p[0] for p in ring]
        ry = [p[1] for p in ring]
        body += struct.pack("<4d", min(rx), min(ry), max(rx), max(ry))
        body += struct.pack("<ii", 1, len(ring))
        body += struct.pack("<i", 0)
        for x, y in ring:
            body += struct.pack("<2d", x, y)
        records.append(body)

    total = 100 + sum(8 + len(b) for b in records)
    shx_total = 100 + 8 * len(records)

    def header(length_words):
        h = struct.pack(">i", 9994) + b"\x00" * 20
        h += struct.pack(">i", length_words)
        h += struct.pack("<ii", 1000, shape_type)
        h += struct.pack("<4d", xmin, ymin, xmax, ymax)
        h += struct.pack("<4d", 0.0, 0.0, 0.0, 0.0)
        return h

    with open(path, "wb") as f:
        f.write(header(total // 2))
        offset = 50
        for i, body in enumerate(records):
            f.write(struct.pack(">ii", i + 1, len(body) // 2))
            f.write(body)
            offset += (8 + len(body)) // 2

    with open(os.path.splitext(path)[0] + ".shx", "wb") as f:
        f.write(header(shx_total // 2))
        offset = 50
        for body in records:
            f.write(struct.pack(">ii", offset, len(body) // 2))
            offset += (8 + len(body)) // 2

    return (xmin, ymin, xmax, ymax)


def _encode(value, width):
    if value is None:
        value = ""
    data = str(value).encode("utf-8")
    if len(data) > width:                      # trim on a character boundary
        data = data[:width]
        while data:
            try:
                data.decode("utf-8")
                break
            except UnicodeDecodeError:
                data = data[:-1]
    return data


def _write_dbf(path, fields, rows):
    """fields: list of (name, type, width, decimals); rows: list of dict."""
    today = datetime.date.today()
    num_rec = len(rows)
    header_len = 32 + 32 * len(fields) + 1
    record_len = 1 + sum(f[2] for f in fields)

    buf = bytearray()
    buf += struct.pack("<B3BIHH", 0x03, today.year - 1900, today.month, today.day,
                       num_rec, header_len, record_len)
    buf += b"\x00" * 20
    for name, ftype, width, dec in fields:
        fname = name.encode("ascii", "replace")[:10].ljust(11, b"\x00")
        buf += fname + ftype.encode("ascii") + b"\x00" * 4
        buf += struct.pack("<BB", width, dec) + b"\x00" * 14
    buf += b"\x0d"

    for row in rows:
        buf += b" "
        for name, ftype, width, dec in fields:
            val = row.get(name)
            if ftype in ("N", "F"):
                try:
                    if val is None or val == "":
                        text = ""
                    elif ftype == "N":
                        text = str(int(round(float(val))))
                    else:
                        text = _fmt_real(float(val), width, dec)
                except (TypeError, ValueError):
                    text = ""
                if len(text) > width:
                    text = text[:width]
                buf += text.rjust(width).encode("ascii")
            else:
                buf += _encode(val, width).ljust(width, b" ")
        buf += b"\x00" * (record_len - 1 - sum(f[2] for f in fields))
    buf += b"\x1a"

    with open(path, "wb") as f:
        f.write(bytes(buf))


def _fmt_real(v, width, dec):
    """Fixed notation when it fits, otherwise the shortest scientific form."""
    text = ("%.*f" % (dec, v))
    if len(text) <= width:
        return text
    trimmed = ("%.*f" % (max(0, min(dec, 6)), v)).rstrip("0").rstrip(".")
    if len(trimmed) <= width:
        return trimmed
    return "%g" % v


# 省系统验收表：字段代码 / 类型 / 长度 / 小数位 / 是否必填
#   DKMC  Char  255  -  M      地块名称
#   DKDM  Char  100  -  M      地块代码
#   XZQDM Char  12   -  M      行政区代码
#   XZQMC Char  100  -  M      行政区名称
#   YDMJ  Float 16   2  M      地块面积
#   DH    Int   16   0  O      带号
#
# 注：DKMC 规范写 255，但 ESRI Shapefile 规范限定字符字段上限 254 字节
#     （dBase 字段宽度字节的理论上限虽为 255，ArcGIS 只认 254）。
#     这里取 254 —— 与省系统已验收通过的样例文件一致。
FIELD_SPEC = [
    ("DKMC", "C", 254, 0, "地块名称", True),
    ("DKDM", "C", 100, 0, "地块代码", True),
    ("XZQDM", "C", 12, 0, "行政区代码", True),
    ("XZQMC", "C", 100, 0, "行政区名称", True),
    ("YDMJ", "F", 16, 2, "地块面积", True),
    ("DH", "N", 16, 0, "带号", False),
]

# ArcGIS / OID 自动维护的系统字段，不属于业务属性
SYSTEM_FIELDS = [
    ("OBJECTID", "N", 10, 0),
    ("Shape_Leng", "F", 19, 11),
    ("Shape_Area", "F", 19, 11),
]

DEFAULT_FIELDS = SYSTEM_FIELDS + [(f[0], f[1], f[2], f[3]) for f in FIELD_SPEC]

FIELD_ALIAS = dict((f[0], f[4]) for f in FIELD_SPEC)
FIELD_REQUIRED = dict((f[0], f[5]) for f in FIELD_SPEC)


def _shp_xml(bbox, count, fields, prj_wkt, epsg, name):
    now = datetime.datetime.now()
    d = now.strftime("%Y%m%d")
    t = now.strftime("%H%M%S")
    flds = []
    for fname, ftype, width, dec in fields:
        if fname in ("OBJECTID", "Shape_Leng", "Shape_Area"):
            continue
        kind = {"C": "String", "N": "Integer", "F": "Double"}.get(ftype, "String")
        alias = FIELD_ALIAS.get(fname, fname)
        flds.append(
            "<attr><attrlabl Sync='TRUE'>%s</attrlabl><attalias Sync='TRUE'>%s</attalias>"
            "<attrtype Sync='TRUE'>%s</attrtype><attwidth Sync='TRUE'>%d</attwidth>"
            "<atprecis Sync='TRUE'>%d</atprecis><attscale Sync='TRUE'>%d</attscale>"
            "<attrdef Sync='TRUE'>%s</attrdef></attr>"
            % (fname, _xml_escape(alias), kind, width,
               0 if ftype == "C" else width, dec, _xml_escape(alias)))
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<metadata xml:lang="zh"><Esri><CreaDate>%(d)s</CreaDate><CreaTime>%(t)s</CreaTime>'
        '<ArcGISFormat>1.0</ArcGISFormat><SyncOnce>FALSE</SyncOnce><DataProperties>'
        '<itemProps><itemName Sync="TRUE">%(name)s</itemName>'
        '<imsContentType Sync="TRUE">002</imsContentType></itemProps>'
        '<coordRef><type Sync="TRUE">Projected</type>'
        '<csUnits Sync="TRUE">Linear Unit: Meter (1.000000)</csUnits>'
        '<peXml Sync="TRUE">%(wkt)s</peXml></coordRef></DataProperties>'
        '<SyncDate>%(d)s</SyncDate><SyncTime>%(t)s00</SyncTime>'
        '<ModDate>%(d)s</ModDate><ModTime>%(t)s00</ModTime></Esri>'
        '<dataIdInfo><spatRpType><SpatRepTypCd value="001" Sync="TRUE"></SpatRepTypCd>'
        '</spatRpType></dataIdInfo>'
        '<refSysInfo><RefSystem><refSysID><identCode code="%(epsg)s" Sync="TRUE">'
        '</identCode><idCodeSpace Sync="TRUE">EPSG</idCodeSpace></refSysID>'
        '</RefSystem></refSysInfo>'
        '<spatRepInfo><VectSpatRep><geometObjs Name="%(name)s">'
        '<geoObjTyp><GeoObjTypCd value="002" Sync="TRUE"></GeoObjTypCd></geoObjTyp>'
        '<geoObjCnt Sync="TRUE">%(count)d</geoObjCnt></geometObjs>'
        '<topLvl><TopoLevCd value="001" Sync="TRUE"></TopoLevCd></topLvl>'
        '</VectSpatRep></spatRepInfo>'
        '<spdoinfo><ptvctinf><esriterm Name="%(name)s"><efeatyp Sync="TRUE">Simple</efeatyp>'
        '<efeageom code="4" Sync="TRUE"></efeageom><esritopo Sync="TRUE">FALSE</esritopo>'
        '<efeacnt Sync="TRUE">%(count)d</efeacnt><spindex Sync="TRUE">TRUE</spindex>'
        '<linrefer Sync="TRUE">FALSE</linrefer></esriterm></ptvctinf></spdoinfo>'
        '<eainfo><detailed Name="%(name)s"><attr>%(flds)s</attr></detailed></eainfo>'
        '</metadata>\n'
    ) % {"d": d, "t": t, "name": os.path.basename(name), "wkt": _xml_escape(prj_wkt),
         "epsg": epsg if epsg else "", "count": count, "flds": "".join(flds)}
    return xml


def _xml_escape(s):
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def write_spatial_index(out_dir, basename, bboxes, file_bbox):
    """写 ESRI 空间索引 .sbn / .sbx。

    结构与 ArcGIS 10.x 输出一致：n 个 shape → n 个节点描述符 + n 个 bin，
    每个 bin 装 1 条记录；.sbx 为 n+1 条 (偏移, 长度) 索引。
    bbox 用大端 double，bin 内坐标量化为 0–255。
    """
    n = len(bboxes)
    if n <= 0 or n > 2000:
        return []
    xmin, ymin, xmax, ymax = file_bbox
    spanx = (xmax - xmin) or 1.0
    spany = (ymax - ymin) or 1.0

    def header(total_bytes, shape_count):
        b = bytearray()
        b += b"\x00\x00\x27\x0a\xff\xff\xfe\x70"          # 魔数 9994 + 版本
        b += b"\x00" * 16                                  # 8..23 保留
        b += struct.pack(">i", total_bytes // 2)           # 24 文件长度（16 位字数）
        b += struct.pack(">i", shape_count)                # 28 要素数
        b += struct.pack(">4d", xmin, ymin, xmax, ymax)     # 32..63 总范围
        b += b"\x00" * 36                                  # 64..99 保留
        return b

    desc_words = 4 * n                                     # 每个描述符 8 字节
    sbn = bytearray(header(108 + 24 * n, n))
    sbn += struct.pack(">i", 1)                            # 100 首个 bin 编号
    sbn += struct.pack(">i", desc_words)                   # 104 描述符区大小
    for i in range(n):                                     # 节点描述符
        sbn += struct.pack(">2i", 2 + i, 1)
    for i, (bx0, by0, bx1, by1) in enumerate(bboxes):
        q = (
            max(0, min(255, int(round((bx0 - xmin) / spanx * 255)))),
            max(0, min(255, int(round((by0 - ymin) / spany * 255)))),
            max(0, min(255, int(round((bx1 - xmin) / spanx * 255)))),
            max(0, min(255, int(round((by1 - ymin) / spany * 255)))),
        )
        sbn += struct.pack(">2i", 2 + i, 4)                # bin 头：编号, 长度
        sbn += bytes(q) + struct.pack(">i", i + 1)         # 记录：量化范围 + 要素号

    sbx = bytearray(header(100 + 8 * (n + 1), n))
    sbx += struct.pack(">2i", 50, desc_words)              # 头部尾部 + 描述符区
    for i in range(n):
        sbx += struct.pack(">2i", (108 + 8 * n + 16 * i) // 2, 4)

    names = []
    for ext, buf in ((".sbn", sbn), (".sbx", sbx)):
        with open(os.path.join(out_dir, basename + ext), "wb") as f:
            f.write(buf)
        names.append(basename + ext)
    return names


def write_shapefile(out_dir, basename, rings, fields, rows, prj_wkt, epsg,
                    close_duplicate=False, write_metadata=True, make_zip=True):
    """写一套面 shapefile，一个环对应一条记录（多地块 = 多要素）。

    rings: 每个地块的顶点列表；rows: 与 rings 等长的属性 dict 列表。
    返回 dict，单要素时 ring/area/length 取第一条，多要素时请用 rings/areas/lengths。
    """
    if not rings:
        raise ValueError("没有可写入的地块")
    if len(rows) != len(rings):
        raise ValueError("地块数与属性条数不一致")

    os.makedirs(out_dir, exist_ok=True)
    cleaned, areas, lengths, bboxes = [], [], [], []
    for pts in rings:
        ring = clean_ring(pts, close_duplicate=close_duplicate)
        cleaned.append(ring)
        areas.append(abs(signed_area(ring)))
        lengths.append(ring_length(ring))
        xs = [p[0] for p in ring]
        ys = [p[1] for p in ring]
        bboxes.append((min(xs), min(ys), max(xs), max(ys)))

    out_rows = []
    for i, (record, area, length) in enumerate(zip(rows, areas, lengths)):
        row = dict(record)
        row["OBJECTID"] = i + 1
        row["Shape_Leng"] = length
        row["Shape_Area"] = area
        if row.get("YDMJ") in (None, "", "auto"):
            row["YDMJ"] = round(area, 2)
        out_rows.append(row)

    shp_path = os.path.join(out_dir, basename + ".shp")
    bbox = _write_shp(shp_path, cleaned)
    _write_dbf(os.path.join(out_dir, basename + ".dbf"), fields, out_rows)

    with open(os.path.join(out_dir, basename + ".prj"), "w", encoding="utf-8") as f:
        f.write(prj_wkt)
    with open(os.path.join(out_dir, basename + ".cpg"), "w", encoding="utf-8") as f:
        f.write("UTF-8")

    produced = [basename + ext for ext in (".shp", ".shx", ".dbf", ".prj", ".cpg")]
    produced += write_spatial_index(out_dir, basename, bboxes, bbox)
    if write_metadata:
        with open(os.path.join(out_dir, basename + ".shp.xml"), "w", encoding="utf-8") as f:
            f.write(_shp_xml(bbox, len(cleaned), fields, prj_wkt, epsg, basename))
        produced.append(basename + ".shp.xml")

    zip_path = None
    if make_zip:
        zip_path = os.path.join(out_dir, basename + ".zip")
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as z:
            for fn in produced:
                z.write(os.path.join(out_dir, fn), fn)

    return {
        "rings": cleaned,
        "areas": areas,
        "lengths": lengths,
        "bbox": bbox,
        "bboxes": bboxes,
        "files": produced,
        "zip": zip_path,
        "count": len(cleaned),
        "ring": cleaned[0],
        "area": areas[0],
        "length": lengths[0],
    }
