# -*- coding: utf-8 -*-
"""Reading coordinate tables from text, .xls, .xlsx, .csv."""
import csv
import io
import os
import re
import zipfile
import xml.etree.ElementTree as ET

_SPLIT = re.compile(r"[,，;；\t ]+")
_NUM = re.compile(r"^[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?$")
_DMS_MARK = re.compile(r"[°′'\":：]")


def parse_dms(text):
    """117°22'15.3\" / 117 22 15.3 / 117:22:15.3  ->  decimal degrees."""
    t = text.strip().replace("″", '"').replace("′", "'").replace("°", "°")
    neg = t.startswith("-")
    t = t.lstrip("+-")
    parts = [p for p in re.split(r"[°'\":：\s]+", t) if p != ""]
    if not parts:
        raise ValueError(text)
    deg = float(parts[0])
    minutes = float(parts[1]) if len(parts) > 1 else 0.0
    seconds = float(parts[2]) if len(parts) > 2 else 0.0
    val = deg + minutes / 60.0 + seconds / 3600.0
    return -val if neg else val


def to_number(token):
    """Return float or raise ValueError; understands degrees-minutes-seconds."""
    t = str(token).strip().strip('"')
    if t == "":
        raise ValueError(token)
    if _DMS_MARK.search(t) and not _NUM.match(t):
        return parse_dms(t)
    t2 = t.replace(" ", "")
    if _NUM.match(t2):
        return float(t2)
    raise ValueError(token)


def parse_coord_text(text):
    """Parse free-form text into [(v1, v2), ...]. Skips blank/header lines."""
    rows, skipped = [], []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        cells = [c for c in _SPLIT.split(line) if c.strip()]
        if len(cells) < 2:
            skipped.append(line)
            continue
        try:
            rows.append((to_number(cells[0]), to_number(cells[1])))
        except ValueError:
            skipped.append(line)
    return rows, skipped


# ---------------------------------------------------------------- spreadsheets
def read_sheets(path):
    """Return [(sheet_name, header, rows), ...] —— 每个有内容的工作表一项。

    .xls/.xlsx 逐工作表读取；.csv/.txt 视为单表，表名取文件名。
    """
    ext = os.path.splitext(path)[1].lower()
    if ext == ".xls":
        return _xls_sheets(path)
    if ext in (".xlsx", ".xlsm"):
        return _xlsx_sheets(path)
    header, rows = _read_csv(path)
    return [(os.path.splitext(os.path.basename(path))[0], header, rows)]


def read_table(path):
    """Return (header_row_or_None, rows) of the first worksheet."""
    items = read_sheets(path)
    if not items:
        return None, []
    return items[0][1], items[0][2]


def _xls_sheets(path):
    import xlrd
    book = xlrd.open_workbook(path)
    out = []
    for idx in range(book.nsheets):
        sheet = book.sheet_by_index(idx)
        rows = [[sheet.cell_value(r, c) for c in range(sheet.ncols)]
                for r in range(sheet.nrows)]
        if not rows:
            continue
        header, body = _split_header(rows)
        out.append((sheet.name, header, body))
    return out


def _xlsx_sheets(path):
    ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    rns = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
    with zipfile.ZipFile(path) as z:
        shared = _xlsx_shared(z, ns)
        out = []
        for name, target in _xlsx_targets(z, ns, rns):
            if target not in z.namelist():
                continue
            rows = _xlsx_rows(z.read(target), ns, shared)
            if not rows:
                continue
            header, body = _split_header(rows)
            out.append((name, header, body))
        return out


def _xlsx_shared(z, ns):
    shared = []
    if "xl/sharedStrings.xml" in z.namelist():
        root = ET.fromstring(z.read("xl/sharedStrings.xml"))
        for si in root.findall(ns + "si"):
            shared.append("".join(t.text or "" for t in si.iter(ns + "t")))
    return shared


def _xlsx_targets(z, ns, rns):
    """[(sheet_name, zip_path)]，跳过隐藏工作表。"""
    names = z.namelist()
    if "xl/workbook.xml" not in names:
        first = sorted(n for n in names if n.startswith("xl/worksheets/sheet"))
        return [("Sheet1", first[0])] if first else []
    wb = ET.fromstring(z.read("xl/workbook.xml"))
    rels = {}
    if "xl/_rels/workbook.xml.rels" in names:
        for r in ET.fromstring(z.read("xl/_rels/workbook.xml.rels")):
            rels[r.get("Id")] = r.get("Target") or ""
    out = []
    holder = wb.find(ns + "sheets")
    for sh in (holder if holder is not None else []):
        if sh.get("state") == "hidden":
            continue
        target = rels.get(sh.get(rns + "id"), "").lstrip("/")
        if not target:
            continue
        if not target.startswith("xl/"):
            target = "xl/" + target
        out.append((sh.get("name") or "Sheet", target))
    return out


def _xlsx_rows(blob, ns, shared):
    root = ET.fromstring(blob)
    rows = []
    for row in root.iter(ns + "row"):
        cells = {}
        for c in row.findall(ns + "c"):
            ref = c.get("r", "")
            col = _col_index(re.sub(r"\d", "", ref))
            kind = c.get("t")
            v = c.find(ns + "v")
            if kind == "inlineStr":
                is_ = c.find(ns + "is")
                val = "".join(t.text or "" for t in is_.iter(ns + "t")) if is_ is not None else ""
            elif v is None:
                val = ""
            elif kind == "s":
                val = shared[int(v.text)]
            else:
                val = v.text
            cells[col] = val
        if cells:
            width = max(cells) + 1
            rows.append([cells.get(i, "") for i in range(width)])
    return rows


def _col_index(letters):
    n = 0
    for ch in letters:
        n = n * 26 + (ord(ch.upper()) - 64)
    return n - 1


def _read_csv(path):
    raw = open(path, "rb").read()
    for enc in ("utf-8-sig", "gbk", "utf-16", "latin-1"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    sample = text[:4096]
    delim = "\t" if sample.count("\t") > sample.count(",") else ","
    rows = [r for r in csv.reader(io.StringIO(text), delimiter=delim) if any(str(c).strip() for c in r)]
    return _split_header(rows)


def _split_header(rows):
    if not rows:
        return None, []
    first = rows[0]
    looks_numeric = any(_is_num(c) for c in first)
    if looks_numeric:
        return None, rows
    return [str(c) for c in first], rows[1:]


def _is_num(v):
    try:
        to_number(v)
        return True
    except Exception:
        return False


def pick_xy_columns(header, rows):
    """Best-effort guess of which two columns hold X and Y."""
    if header:
        lower = [str(h).strip().lower() for h in header]
        for keys in (("经度", "纬度"), ("lon", "lat"), ("x", "y")):
            try:
                i = next(k for k, h in enumerate(lower) if keys[0] in h)
                j = next(k for k, h in enumerate(lower) if keys[1] in h)
                if i != j:
                    return i, j
            except StopIteration:
                pass
    best = None
    for r in rows[:20]:
        nums = [(idx, to_number(c)) for idx, c in enumerate(r) if _is_num(c)]
        if len(nums) >= 2:
            pair = (nums[0][0], nums[1][0])
            if best is None:
                best = pair
    return best if best else (0, 1)
