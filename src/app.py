# -*- coding: utf-8 -*-
"""地块矢量文件生成器 —— 输入坐标 + 属性，输出省系统可用的 Shapefile。

双击运行，无需安装 Python 环境。
"""
import json
import os
import shutil
import sys
import webbrowser

import tkinter as tk
from tkinter import ttk, filedialog, messagebox

import geo
import build as core
import parsers
import shpio

APP_TITLE = "地块矢量文件生成器  v1.0.0.1"
APP_VERSION = "1.0.0.1"
CONFIG_NAME = "config.json"

# ---- 署名信息：如需修改，只改这几行即可
AUTHOR = "琅珝"
AUTHOR_LINE = "by 琅珝"
EMAIL = "lx21413@foxmail.com"
GITHUB_URL = "https://github.com/LangXu6"
GITHUB_TEXT = "github.com/LangXu6"
BILI_URL = "https://space.bilibili.com/297016991"
BILI_TEXT = "space.bilibili.com/297016991"

# ---- 开源许可：Apache License 2.0
LICENSE_NAME = "Apache License 2.0"
LICENSE_URL = "https://www.apache.org/licenses/LICENSE-2.0"
LICENSE_HINT = "可自由使用 / 修改 / 商用，保留版权与许可声明"

ELL_LABEL = {
    "CGCS2000": "CGCS2000（国家大地坐标系 2000）",
    "XIAN80": "西安 1980（Xian 1980）",
    "BEIJING54": "北京 1954（Beijing 1954）",
}


# --------------------------------------------------------------------- utils
def res_path(*parts):
    """打包成 exe 后资源在临时解包目录里，按 _MEIPASS 定位。"""
    base = getattr(sys, "_MEIPASS", None) or os.path.dirname(os.path.abspath(__file__))
    return os.path.join(base, *parts)


def _fmt(v):
    return ("%.6f" % v).rstrip("0").rstrip(".")


def _shoelace(points):
    s = 0.0
    n = len(points)
    for i in range(n):
        x1, y1 = points[i]
        x2, y2 = points[(i + 1) % n]
        s += x1 * y2 - x2 * y1
    return s / 2.0


def _perimeter(points):
    n = len(points)
    return sum(((points[i][0] - points[(i + 1) % n][0]) ** 2 +
                (points[i][1] - points[(i + 1) % n][1]) ** 2) ** 0.5 for i in range(n))


# 表头里可能出现的字段列名（用来从表格直接读属性，省得手工重填）
COLUMN_ALIASES = {
    "DKMC": ("地块名称", "地块名", "DKMC"),
    "DKDM": ("地块代码", "地块编号", "地块号", "DKDM"),
    "XZQDM": ("行政区代码", "行政区划代码", "区县代码", "XZQDM"),
    "XZQMC": ("行政区名称", "行政区划名称", "区县名称", "行政区", "XZQMC"),
    "YDMJ": ("地块面积", "面积", "YDMJ"),
}


def _sheet_attrs(header, rows):
    """从表头识别字段列，取该列第一个非空值作为这个地块的属性。"""
    out = {}
    if not header:
        return out
    heads = [str(h).strip() for h in header]
    for key, names in COLUMN_ALIASES.items():
        idx = None
        for alias in names:
            for k, head in enumerate(heads):
                if head and (head == alias or alias in head):
                    idx = k
                    break
            if idx is not None:
                break
        if idx is None:
            continue
        for row in rows:
            if idx >= len(row):
                continue
            val = row[idx]
            if isinstance(val, float):
                val = "%d" % val if abs(val - int(val)) < 1e-9 else "%.2f" % val
            val = str(val).strip()
            if val:
                out[key] = val
                break
    return out


def zone_list(width):
    return list(range(25, 46)) if width == 3 else list(range(13, 24))


# ---------------------------------------------------------------- CRS dialog
class CrsDialog(tk.Toplevel):
    """坐标系统选择窗口，层级与命名对齐 ArcGIS 的「高斯-克吕格」目录。"""

    def __init__(self, master, current):
        super().__init__(master)
        self.title("选择坐标系")
        self.geometry("880x716")
        self.minsize(780, 620)
        self.result = None
        self._current = dict(current or {})
        self._build()
        self._fill("")
        self.transient(master)
        self.grab_set()
        self.after(90, self._focus_current)
        self.bind("<Escape>", lambda e: self._cancel())
        self.bind("<Return>", lambda e: self._confirm())

    # ------------------------------------------------------------------ build
    def _build(self):
        root = ttk.Frame(self, padding=(12, 10, 12, 10))
        root.pack(fill="both", expand=True)
        root.columnconfigure(0, weight=1)
        root.rowconfigure(2, weight=1)

        head = ttk.Frame(root)
        head.grid(row=0, column=0, sticky="ew")
        head.columnconfigure(1, weight=1)
        ttk.Label(head, text="高斯-克吕格投影坐标系").grid(row=0, column=0, sticky="w")
        ttk.Label(head, text="筛选").grid(row=0, column=1, sticky="e", padx=(0, 6))
        self.var_filter = tk.StringVar()
        ttk.Entry(head, textvariable=self.var_filter, width=24).grid(row=0, column=2, sticky="e")
        self.var_filter.trace_add("write", lambda *a: self._fill(self.var_filter.get()))

        ttk.Label(root, text="按「基准面 → 分带方式 → 带号」逐级展开，双击条目即可选中；"
                             "筛选可输入带号、中央经线或 EPSG 代码",
                  style="Hint.TLabel").grid(row=1, column=0, sticky="w", pady=(4, 6))

        box = ttk.Frame(root)
        box.grid(row=2, column=0, sticky="nsew")
        box.columnconfigure(0, weight=1)
        box.rowconfigure(0, weight=1)
        self.tree = ttk.Treeview(box, columns=("zone", "cm", "epsg"),
                                 selectmode="browse", height=13)
        self.tree.heading("#0", text="坐标系")
        self.tree.heading("zone", text="带号")
        self.tree.heading("cm", text="中央经线")
        self.tree.heading("epsg", text="EPSG")
        self.tree.column("#0", width=480, stretch=True)
        self.tree.column("zone", width=70, anchor="center", stretch=False)
        self.tree.column("cm", width=90, anchor="center", stretch=False)
        self.tree.column("epsg", width=80, anchor="center", stretch=False)
        self.tree.grid(row=0, column=0, sticky="nsew")
        sb = ttk.Scrollbar(box, orient="vertical", command=self.tree.yview)
        sb.grid(row=0, column=1, sticky="ns")
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.bind("<<TreeviewSelect>>", lambda e: self._on_select())
        self.tree.bind("<Double-1>", lambda e: self._confirm())

        det = ttk.LabelFrame(root, text=" 详细信息 ", padding=(8, 4, 8, 6))
        det.grid(row=3, column=0, sticky="ew", pady=(8, 0))
        det.columnconfigure(0, weight=1)
        self.detail = tk.Text(det, height=6, wrap="word", font=("Consolas", 9),
                              padx=6, pady=3, spacing1=2, spacing3=2,
                              relief="solid", borderwidth=1, state="disabled")
        self.detail.grid(row=0, column=0, sticky="ew")

        bar = ttk.Frame(root)
        bar.grid(row=4, column=0, sticky="ew", pady=(10, 0))
        self.lbl_sel = ttk.Label(bar, text="", style="Proj.TLabel")
        self.lbl_sel.pack(side="left")
        ttk.Button(bar, text="取消", command=self._cancel).pack(side="right")
        self.btn_ok = ttk.Button(bar, text="确定", command=self._confirm, state="disabled")
        self.btn_ok.pack(side="right", padx=(0, 8))

    # ------------------------------------------------------------------- fill
    def _fill(self, needle):
        tree = self.tree
        for iid in tree.get_children(""):
            tree.delete(iid)
        needle = (needle or "").strip().lower()
        cur = self._current
        target = None

        tree.insert("", "end", iid="auto", text="自动识别（按输入坐标的经度取带号）",
                    values=("", "", ""))
        if cur.get("mode") == "auto":
            target = "auto"

        gk = "gk"
        tree.insert("", "end", iid=gk, text="Gauss Kruger（高斯-克吕格）",
                    values=("", "", ""), open=True)

        for ell_key in ("CGCS2000", "XIAN80", "BEIJING54"):
            enode = "e:" + ell_key
            tree.insert(gk, "end", iid=enode, text=ELL_LABEL[ell_key],
                        values=("", "", ""), open=(needle != ""))
            for width in (3, 6):
                for prefix in (True, False):
                    grp = "g:%s:%d:%d" % (ell_key, width, int(prefix))
                    if prefix:
                        gtext = ("%d Degree GK Zone（带号型 · 带号 %d–%d · 东坐标含带号前缀）"
                                 % (width, zone_list(width)[0], zone_list(width)[-1]))
                    else:
                        gtext = "%d Degree GK CM（中央经线型 · 东坐标固定 500000）" % width
                    tree.insert(enode, "end", iid=grp, text=gtext, values=("", "", ""))
                    matched = 0
                    for zone in zone_list(width):
                        cm = geo.central_meridian(zone, width)
                        prj = geo.prj_name(ell_key, width, zone, prefix, cm)
                        display = prj.replace("_", " ")
                        code = geo.epsg_code(ell_key, width, zone, prefix)
                        hay = "%s %d %s" % (display.lower(), zone, code or "")
                        if needle and needle not in hay and needle not in ("%g" % cm):
                            continue
                        leaf = "c:%s:%d:%d:%d" % (ell_key, width, int(prefix), zone)
                        tree.insert(grp, "end", iid=leaf, text=display,
                                    values=(zone, "%g°" % cm,
                                            str(code) if code else "—"))
                        matched += 1
                        if (cur.get("mode") == "manual" and cur.get("ell") == ell_key
                                and int(cur.get("width", 0)) == width
                                and bool(cur.get("prefix")) == prefix
                                and int(cur.get("zone", -1)) == zone):
                            target = leaf
                            tree.item(enode, open=True)
                            tree.item(grp, open=True)
                    if matched == 0:
                        tree.delete(grp)
                    elif needle:
                        tree.item(grp, open=True)
            if not tree.get_children(enode):
                tree.delete(enode)

        if target:
            tree.selection_set(target)
            tree.focus(target)
            tree.see(target)
            self._on_select()

    def _focus_current(self):
        sel = self.tree.selection()
        if sel:
            self.tree.focus(sel[0])
            self._on_select()

    # --------------------------------------------------------------- handlers
    def _current_item(self):
        sel = self.tree.selection()
        return sel[0] if sel else None

    def _on_select(self):
        iid = self._current_item()
        if not iid:
            self.btn_ok.configure(state="disabled")
            return
        if iid == "auto":
            self.btn_ok.configure(state="normal")
            self.lbl_sel.configure(text="自动识别")
            self._show_detail(
                "自动识别\n\n"
                "按输入坐标的经度自动确定带号，基准面与分带方式沿用最近一次选择"
                "（默认 CGCS2000 · 3 度带 · 带号型）。\n"
                "若输入本身是平面坐标且带带号前缀（如 39500000），也会从坐标中读出带号。")
            return
        if iid.startswith("c:"):
            _, ell_key, width, prefix, zone = iid.split(":")
            width, zone, prefix = int(width), int(zone), bool(int(prefix))
            cm = geo.central_meridian(zone, width)
            prj = geo.prj_name(ell_key, width, zone, prefix, cm)
            code = geo.epsg_code(ell_key, width, zone, prefix)
            fe = zone * 1000000 + 500000 if prefix else 500000
            self.btn_ok.configure(state="normal")
            self.lbl_sel.configure(text=prj.replace("_", " "))
            head = ("名称（ArcGIS 显示）：%s\n"
                    "数据集名（.prj 内）：%s\n"
                    "带号：%d     中央经线：%g°     东坐标假值：%d      %s"
                    % (prj.replace("_", " "), prj, zone, cm, fe,
                       ("EPSG:%d" % code) if code else "无对应 EPSG 代码"))
            self._show_detail(head)
            return
        self.btn_ok.configure(state="disabled")
        self.lbl_sel.configure(text="")

    def _show_detail(self, text):
        self.detail.configure(state="normal")
        self.detail.delete("1.0", "end")
        self.detail.insert("1.0", text)
        self.detail.configure(state="disabled")

    def _confirm(self):
        iid = self._current_item()
        if iid == "auto":
            self.result = dict(self._current)
            self.result["mode"] = "auto"
            self.destroy()
            return
        if not iid or not iid.startswith("c:"):
            return
        _, ell_key, width, prefix, zone = iid.split(":")
        self.result = {"mode": "manual", "ell": ell_key, "width": int(width),
                       "zone": int(zone), "prefix": bool(int(prefix))}
        self.destroy()

    def _cancel(self):
        self.result = None
        self.destroy()


# ------------------------------------------------------------------------ app
# ---------------------------------------------------------------- tip dialog
class TipDialog(tk.Toplevel):
    """打赏窗口：微信 / 支付宝 收款码并排显示。"""

    def __init__(self, master):
        super().__init__(master)
        self.title("请喝杯咖啡")
        self.resizable(False, False)
        self.transient(master)
        self._bg = self.cget("bg")
        self._imgs = []
        self._build()
        self.update_idletasks()
        self._center(master)
        self.grab_set()
        self.bind("<Escape>", lambda e: self.destroy())
        self.bind("<Return>", lambda e: self.destroy())

    # ------------------------------------------------------------------ build
    def _build(self):
        bg = self._bg
        root = tk.Frame(self, bg=bg, padx=30, pady=22)
        root.pack(fill="both", expand=True)

        tk.Label(root, text="请 %s 喝杯咖啡" % AUTHOR, bg=bg,
                 font=("Microsoft YaHei UI", 15, "bold")).pack(anchor="w")
        tk.Label(root, bg=bg, fg="#6b7280", justify="left",
                 font=("Microsoft YaHei UI", 9),
                 text="这个工具把描点、转坐标、拼字段的活压到了几秒钟。\n"
                      "如果它确实省下了你的时间，欢迎请我喝一杯，金额随意。").pack(
            anchor="w", pady=(8, 16))

        rowf = tk.Frame(root, bg=bg)
        rowf.pack()
        self._cell(rowf, 0, "wx.png", "微信支付", "#07c160")
        self._cell(rowf, 1, "ali.png", "支付宝", "#1677ff")

        tk.Label(root, text="扫码后输入金额即可，感谢支持。", bg=bg, fg="#b0b7c3",
                 font=("Microsoft YaHei UI", 8)).pack(pady=(14, 0))

        bar = tk.Frame(root, bg=bg)
        bar.pack(fill="x", pady=(12, 0))
        tk.Label(bar, text="© %s  %s" % (2026, AUTHOR), bg=bg, fg="#b0b7c3",
                 font=("Microsoft YaHei UI", 8)).pack(side="left")
        ttk.Button(bar, text="关闭", width=10, command=self.destroy).pack(side="right")

    def _cell(self, parent, col, name, label, colour):
        bg = self._bg
        cell = tk.Frame(parent, bg=bg)
        cell.grid(row=0, column=col, padx=(0, 26) if col == 0 else (0, 0))
        box = tk.Frame(cell, bg="#ffffff", highlightthickness=1,
                       highlightbackground="#e5e7eb")
        box.pack()
        try:
            img = tk.PhotoImage(file=res_path("assets", name))
            self._imgs.append(img)
            tk.Label(box, image=img, bg="#ffffff", bd=0).pack(padx=9, pady=9)
        except Exception:
            tk.Label(box, text="二维码缺失", bg="#ffffff", fg="#b0b7c3",
                     width=20, height=10).pack(padx=9, pady=9)
        tk.Label(cell, text=label, bg=bg, fg=colour,
                 font=("Microsoft YaHei UI", 10, "bold")).pack(pady=(8, 0))

    def _center(self, master):
        try:
            w, h = self.winfo_width(), self.winfo_height()
            px, py = master.winfo_rootx(), master.winfo_rooty()
            pw, ph = master.winfo_width(), master.winfo_height()
            self.geometry("+%d+%d" % (px + (pw - w) // 2,
                                      max(0, py + (ph - h) // 2)))
        except Exception:
            pass


# --------------------------------------------------------------- about dialog
class AboutDialog(tk.Toplevel):
    """关于窗口：软件信息与作者署名。"""

    def __init__(self, master):
        super().__init__(master)
        self.title("关于")
        self.resizable(False, False)
        self.transient(master)
        self._bg = self.cget("bg")
        self._build()
        self.update_idletasks()
        self._center(master)
        self.grab_set()
        self.bind("<Escape>", lambda e: self.destroy())
        self.bind("<Return>", lambda e: self.destroy())

    # ------------------------------------------------------------------ build
    def _build(self):
        bg = self._bg
        root = tk.Frame(self, bg=bg, padx=26, pady=18)
        root.pack(fill="both", expand=True)

        head = tk.Frame(root, bg=bg)
        head.pack(fill="x")

        cv = tk.Canvas(head, width=54, height=54, bg=bg, highlightthickness=0)
        cv.pack(side="left", padx=(0, 14))
        cv.create_polygon(6, 4, 48, 4, 50, 6, 50, 48, 48, 50, 6, 50, 4, 48, 4, 6,
                          fill="#0f62fe", outline="", smooth=True)
        poly = (17, 35, 19, 17, 34, 15, 44, 21, 43, 40, 27, 43)
        cv.create_polygon(poly, fill="", outline="#ffffff", width=2)
        for i in range(0, len(poly), 2):
            cv.create_oval(poly[i] - 2, poly[i + 1] - 2,
                           poly[i] + 2, poly[i + 1] + 2,
                           fill="#ffffff", outline="")

        names = tk.Frame(head, bg=bg)
        names.pack(side="left", anchor="n", pady=(4, 0))
        tk.Label(names, text="地块矢量文件生成器", bg=bg,
                 font=("Microsoft YaHei UI", 13, "bold")).pack(anchor="w")
        tk.Label(names, text="v%s   ·   省系统 Shapefile 生成工具" % APP_VERSION,
                 bg=bg, fg="#6b7280",
                 font=("Microsoft YaHei UI", 9)).pack(anchor="w", pady=(3, 0))

        tk.Label(root, justify="left", bg=bg, fg="#374151",
                 font=("Microsoft YaHei UI", 9),
                 text=("输入坐标与字段属性，一键生成 .shp / .shx / .dbf / .prj / .cpg\n"
                       "及 .shp.xml 元数据，并打包成可直接上传省系统的 zip。\n"
                       "投影采用 CGCS2000 高斯-克吕格分带，与 ArcGIS 输出一致。")
                 ).pack(anchor="w", pady=(14, 0))

        ttk.Separator(root, orient="horizontal").pack(fill="x", pady=12)

        info = tk.Frame(root, bg=bg)
        info.pack(fill="x")
        info.columnconfigure(1, weight=1)

        def row(r, key):
            tk.Label(info, text=key, bg=bg, fg="#9ca3af", width=7, anchor="e",
                     font=("Microsoft YaHei UI", 9)).grid(
                row=r, column=0, sticky="e", padx=(0, 10), pady=4)

        row(0, "作者")
        tk.Label(info, text=AUTHOR_LINE, bg=bg, fg="#111827",
                 font=("Microsoft YaHei UI", 9, "bold")).grid(
            row=0, column=1, sticky="w", pady=4)

        row(1, "邮箱")
        self.lbl_mail = self._link(info, EMAIL, self._copy_mail)
        self.lbl_mail.grid(row=1, column=1, sticky="w", pady=4)
        self.lbl_hint = tk.Label(info, text="点击复制", bg=bg, fg="#b0b7c3",
                                 font=("Microsoft YaHei UI", 8))
        self.lbl_hint.grid(row=1, column=2, sticky="w", padx=(10, 0), pady=4)

        row(2, "GitHub")
        self._link(info, GITHUB_TEXT,
                   lambda: webbrowser.open(GITHUB_URL)).grid(
            row=2, column=1, sticky="w", pady=4)
        tk.Label(info, text="点击打开", bg=bg, fg="#b0b7c3",
                 font=("Microsoft YaHei UI", 8)).grid(
            row=2, column=2, sticky="w", padx=(12, 0), pady=4)

        row(3, "B站")
        self._link(info, BILI_TEXT,
                   lambda: webbrowser.open(BILI_URL)).grid(
            row=3, column=1, sticky="w", pady=4)
        tk.Label(info, text="点击打开", bg=bg, fg="#b0b7c3",
                 font=("Microsoft YaHei UI", 8)).grid(
            row=3, column=2, sticky="w", padx=(12, 0), pady=4)

        row(4, "许可")
        self._link(info, LICENSE_NAME, self._open_license).grid(
            row=4, column=1, sticky="w", pady=4)
        tk.Label(info, text="点击查看", bg=bg, fg="#b0b7c3",
                 font=("Microsoft YaHei UI", 8)).grid(
            row=4, column=2, sticky="w", padx=(12, 0), pady=4)

        tk.Label(root, text=LICENSE_HINT, bg=bg, fg="#9ca3af", justify="left",
                 font=("Microsoft YaHei UI", 8)).pack(anchor="w", pady=(8, 0))

        # ---- 打赏（用 tk.Button：ttk 在 Windows 默认主题下不渲染自定义底色）
        card = tk.Frame(root, bg="#f2edff", padx=16, pady=11)
        card.pack(fill="x", pady=(16, 0))
        tk.Label(card, text="请 %s 喝杯咖啡" % AUTHOR, bg="#f2edff",
                 font=("Microsoft YaHei UI", 10, "bold")).pack(anchor="w")
        tk.Label(card, bg="#f2edff", fg="#6b7280", justify="left",
                 font=("Microsoft YaHei UI", 8),
                 text="工具帮你省下了时间的话，欢迎请我喝一杯。").pack(
            anchor="w", pady=(3, 0))
        tip_btn = tk.Button(root, text="请喝咖啡 · 支持作者",
                            command=self._show_tip,
                            bg="#7c5cf0", fg="#ffffff",
                            activebackground="#5b3fd0", activeforeground="#ffffff",
                            relief="flat", bd=0, highlightthickness=0,
                            font=("Microsoft YaHei UI", 9, "bold"),
                            cursor="hand2", pady=7)
        tip_btn.pack(fill="x", pady=(8, 0))
        tip_btn.bind("<Enter>", lambda e: tip_btn.configure(bg="#6a4ce0"))
        tip_btn.bind("<Leave>", lambda e: tip_btn.configure(bg="#7c5cf0"))

        ttk.Separator(root, orient="horizontal").pack(fill="x", pady=(14, 10))

        bar = tk.Frame(root, bg=bg)
        bar.pack(fill="x")
        tk.Label(bar, text="© %s  %s   ·   Apache-2.0" % (2026, AUTHOR), bg=bg,
                 fg="#b0b7c3",
                 font=("Microsoft YaHei UI", 8)).pack(side="left")
        ttk.Button(bar, text="确定", width=10, command=self.destroy).pack(side="right")
        ttk.Button(bar, text="写邮件", command=self._send_mail).pack(
            side="right", padx=(0, 8))

    def _link(self, parent, text, cmd):
        font = ("Microsoft YaHei UI", 9, "underline")
        lbl = tk.Label(parent, text=text, bg=self._bg, fg="#0f62fe",
                       cursor="hand2", font=font)
        lbl.bind("<Button-1>", lambda e: cmd())
        lbl.bind("<Enter>", lambda e: lbl.configure(fg="#0b4fd0"))
        lbl.bind("<Leave>", lambda e: lbl.configure(fg="#0f62fe"))
        return lbl

    # --------------------------------------------------------------- handlers
    def _open_license(self):
        """优先打开随包分发的 LICENSE，找不到时退回官方在线全文。"""
        if getattr(sys, "frozen", False):
            base = os.path.dirname(os.path.abspath(sys.executable))
        else:
            base = os.path.dirname(os.path.abspath(__file__))
        for folder in (base, os.getcwd()):
            for name in ("LICENSE", "LICENSE.txt", "LICENSE.md"):
                path = os.path.join(folder, name)
                if os.path.isfile(path):
                    try:
                        os.startfile(path)
                        return
                    except Exception:
                        pass
        try:
            webbrowser.open(LICENSE_URL)
        except Exception:
            pass

    def _copy_mail(self):
        try:
            self.clipboard_clear()
            self.clipboard_append(EMAIL)
            self.lbl_hint.configure(text="已复制", fg="#137333")
            self.after(1800, lambda: self.lbl_hint.configure(
                text="点击复制", fg="#b0b7c3"))
        except tk.TclError:
            pass

    def _send_mail(self):
        try:
            webbrowser.open("mailto:%s?subject=%s" % (
                EMAIL, "地块矢量文件生成器 反馈"))
        except Exception:
            self._copy_mail()

    def _show_tip(self):
        dlg = TipDialog(self)
        self.wait_window(dlg)
        try:
            self.grab_set()
        except tk.TclError:
            pass

    def _center(self, master):
        try:
            w, h = self.winfo_width(), self.winfo_height()
            px, py = master.winfo_rootx(), master.winfo_rooty()
            pw, ph = master.winfo_width(), master.winfo_height()
            self.geometry("+%d+%d" % (px + (pw - w) // 2, py + max(0, (ph - h) // 3)))
        except Exception:
            pass


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(APP_TITLE)
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        w, h = min(1140, sw - 60), min(845, sh - 80)
        self.geometry("%dx%d+%d+%d" % (w, h, max(0, (sw - w) // 2), 20))
        self.minsize(1000, 700)
        self._last_dir = ""
        self._name_auto = True
        self.plots = []          # 多地块：每项 {name, text, attrs, auto_area}
        self.cur = 0             # 当前正在编辑的地块下标
        self._switching = False  # 切换地块期间抑制联动
        self.cfg = self._load_config()
        self.crs = {"mode": "auto", "ell": "CGCS2000", "width": 3,
                    "zone": 39, "prefix": True}

        self._init_style()
        self._build_ui()
        self._apply_config()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.after(120, self._refresh_all)

    # ------------------------------------------------------------------ style
    def _init_style(self):
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        base = ("Microsoft YaHei UI", 9)
        self.option_add("*Font", base)
        bg = self.cget("bg")
        style.configure(".", font=base)
        style.configure("TLabel", background=bg)
        style.configure("Hint.TLabel", foreground="#6b7280")
        style.configure("Head.TLabel", font=("Microsoft YaHei UI", 15, "bold"))
        style.configure("Sub.TLabel", foreground="#6b7280")
        style.configure("Proj.TLabel", foreground="#0f62fe",
                        font=("Microsoft YaHei UI", 9, "bold"))
        style.configure("OK.TLabel", foreground="#137333",
                        font=("Microsoft YaHei UI", 9, "bold"))
        style.configure("Warn.TLabel", foreground="#b45309")
        style.configure("TLabelframe", background=bg)
        style.configure("TLabelframe.Label", font=("Microsoft YaHei UI", 9, "bold"),
                        foreground="#111827")
        style.configure("Accent.TButton", font=("Microsoft YaHei UI", 10, "bold"))
        style.configure("Big.TButton", font=("Microsoft YaHei UI", 9, "bold"))
        style.configure("TCheckbutton", background=bg)
        style.configure("TRadiobutton", background=bg)
        style.configure("Treeview", rowheight=21)

    def _check(self, parent, text, variable, command=None):
        """原生复选框。

        clam 主题的勾选状态画成一个叉（✗），和「未选中 / 出错」容易混淆，
        这里改用 tk 原生控件，选中时是清晰的对号。
        """
        bg = self.cget("bg")
        return tk.Checkbutton(parent, text=text, variable=variable, command=command,
                              bg=bg, activebackground=bg, fg="#111827",
                              selectcolor="#ffffff", highlightthickness=0,
                              bd=0, anchor="w")

    # --------------------------------------------------------------------- ui
    def _build_ui(self):
        root = ttk.Frame(self, padding=(14, 10, 14, 10))
        root.pack(fill="both", expand=True)
        root.columnconfigure(0, weight=1)
        root.rowconfigure(2, weight=1)

        head = ttk.Frame(root)
        head.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        head.columnconfigure(0, weight=1)
        ttk.Label(head, text="地块矢量文件生成器", style="Head.TLabel").grid(
            row=0, column=0, sticky="w")
        ttk.Label(head, text="输入坐标与属性 → 自动生成 .shp / .shx / .dbf / .prj / .cpg 及 zip 压缩包",
                  style="Sub.TLabel").grid(row=1, column=0, sticky="w")
        ttk.Button(head, text="关于", width=9,
                   command=self._show_about).grid(
            row=0, column=1, rowspan=2, sticky="e", padx=(10, 0))

        # ---- coordinate system
        cf = ttk.LabelFrame(root, text=" 坐标系 ", padding=(10, 6, 10, 8))
        cf.grid(row=1, column=0, sticky="ew", pady=(0, 8))
        cf.columnconfigure(5, weight=1)

        self.var_crsmode = tk.StringVar(value="auto")
        ttk.Radiobutton(cf, text=" 自动识别（按经度取带号）", value="auto",
                        variable=self.var_crsmode, command=self._on_crsmode).grid(
            row=0, column=0, sticky="w")
        ttk.Radiobutton(cf, text=" 手动指定坐标系", value="manual",
                        variable=self.var_crsmode, command=self._on_crsmode).grid(
            row=0, column=1, sticky="w", padx=(16, 8))
        ttk.Button(cf, text="选择坐标系…", style="Big.TButton",
                   command=self._choose_crs).grid(row=0, column=2, sticky="w")

        self.var_close = tk.BooleanVar(value=True)
        self._check(cf, "首尾点重复存储", self.var_close,
                    self._refresh_all).grid(row=0, column=3, sticky="w", padx=(20, 0))
        self.lbl_crs = ttk.Label(cf, text="", style="Proj.TLabel")
        self.lbl_crs.grid(row=1, column=0, columnspan=6, sticky="w", pady=(7, 0))

        # ---- body
        body = ttk.Frame(root)
        body.grid(row=2, column=0, sticky="nsew")
        body.columnconfigure(0, weight=1)
        body.rowconfigure(0, weight=1)

        pf = ttk.LabelFrame(body, text=" 坐标数据 ", padding=(8, 6, 8, 8))
        pf.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        pf.columnconfigure(0, weight=1)
        pf.rowconfigure(4, weight=1)

        bar = ttk.Frame(pf)
        bar.grid(row=0, column=0, sticky="ew")
        self.var_mode = tk.StringVar(value="geo")
        ttk.Radiobutton(bar, text=" 经纬度（度）", value="geo", variable=self.var_mode,
                        command=self._refresh_all).pack(side="left")
        ttk.Radiobutton(bar, text=" 平面坐标（米）", value="proj", variable=self.var_mode,
                        command=self._refresh_all).pack(side="left", padx=(14, 0))
        self.lbl_order = ttk.Label(bar, text="", style="Hint.TLabel")
        self.lbl_order.pack(side="left", padx=(14, 0))

        # 示范表格：随程序附带，点一下用 Excel 打开查看/填写
        lnk_demo = tk.Label(bar, text="示范表格 ↗", fg="#0a66c2", cursor="hand2",
                            font=("Microsoft YaHei UI", 9, "underline"))
        lnk_demo.pack(side="right")
        lnk_demo.bind("<Button-1>", lambda e: self._open_demo_table())

        btn = ttk.Frame(pf)
        btn.grid(row=2, column=0, sticky="ew", pady=(8, 4))
        ttk.Button(btn, text="导入 Excel / CSV…", command=self._import_file).pack(side="left")
        mb = ttk.Menubutton(btn, text="粘贴示例 ▾")
        demo_menu = tk.Menu(mb, tearoff=False)
        demo_menu.add_command(label="经纬度示例（度）",
                              command=lambda: self._fill_demo("geo"))
        demo_menu.add_command(label="高斯投影示例（北 X, 东 Y）",
                              command=lambda: self._fill_demo("proj"))
        mb.configure(menu=demo_menu)
        mb.pack(side="left", padx=(6, 0))
        ttk.Button(btn, text="反转点序", command=self._reverse_points).pack(side="left", padx=(6, 0))
        ttk.Button(btn, text="清空", command=self._clear_coords).pack(side="left", padx=(6, 0))

        wrap = ttk.Frame(pf)
        wrap.grid(row=4, column=0, sticky="nsew")
        wrap.columnconfigure(0, weight=1)
        wrap.rowconfigure(0, weight=1)
        self.txt = tk.Text(wrap, wrap="none", font=("Consolas", 10), undo=True,
                           relief="solid", borderwidth=1, height=12)
        self.txt.grid(row=0, column=0, sticky="nsew")
        ys = ttk.Scrollbar(wrap, orient="vertical", command=self.txt.yview)
        ys.grid(row=0, column=1, sticky="ns")
        self.txt.configure(yscrollcommand=ys.set)
        self.txt.bind("<KeyRelease>", lambda e: self._refresh_all())
        self.txt.bind("<<Paste>>", lambda e: self.after(60, self._refresh_all))

        self.lbl_stat = ttk.Label(pf, text="", style="Hint.TLabel")
        self.lbl_stat.grid(row=5, column=0, sticky="w", pady=(6, 0))

        af = ttk.LabelFrame(body, text=" 字段属性 ", padding=(10, 6, 10, 8))
        af.grid(row=0, column=1, sticky="nsew", padx=(0, 8))
        af.columnconfigure(1, weight=1)

        # ---- 多地块切换条（仅在导入多个工作表后出现）
        self.plot_bar = ttk.Frame(af)
        self.plot_bar.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 6))
        self.plot_bar.columnconfigure(1, weight=1)
        ttk.Button(self.plot_bar, text="◀", width=3,
                   command=lambda: self._step_plot(-1)).grid(row=0, column=0)
        self.cmb_plot = ttk.Combobox(self.plot_bar, state="readonly", width=12)
        self.cmb_plot.grid(row=0, column=1, sticky="ew", padx=4)
        self.cmb_plot.bind("<<ComboboxSelected>>", self._on_plot_pick)
        ttk.Button(self.plot_bar, text="▶", width=3,
                   command=lambda: self._step_plot(1)).grid(row=0, column=2)
        self.lbl_plot = ttk.Label(af, text="", style="Hint.TLabel")
        self.lbl_plot.grid(row=1, column=0, columnspan=2, sticky="w", pady=(0, 4))
        self.plot_bar.grid_remove()
        self.lbl_plot.grid_remove()

        self.ent = {}
        self.wid = {}
        # 中文别名在前（给人看），英文简写在后（写入 .dbf 的字段名）
        rows = [(f[0], "%s %s" % (f[4], f[0])) for f in shpio.FIELD_SPEC]
        r = 2
        for key, label in rows:
            ttk.Label(af, text=label).grid(row=r, column=0, sticky="w", pady=1, padx=(0, 8))
            var = tk.StringVar()
            # 带号由坐标系决定，只读展示，避免与 zone 不一致
            state = "readonly" if key == "DH" else "normal"
            e = ttk.Entry(af, textvariable=var, width=22, state=state)
            e.grid(row=r, column=1, sticky="ew", pady=1)
            self.ent[key] = var
            self.wid[key] = e
            r += 1

        self.var_auto_area = tk.BooleanVar(value=False)
        self._check(af, "地块面积取图形面积（勾选后自动计算）", self.var_auto_area,
                    self._toggle_area).grid(row=r, column=0, columnspan=2,
                                            sticky="w", pady=(2, 0))
        r += 1
        ttk.Separator(af, orient="horizontal").grid(row=r, column=0, columnspan=2,
                                                    sticky="ew", pady=(6, 4))
        r += 1
        small = ("Microsoft YaHei UI", 8)
        ttk.Label(af, style="Hint.TLabel", justify="left", font=small,
                  text="DKMC 文本255 M\nDKDM 文本100 M\nXZQDM 文本12 M").grid(
            row=r, column=0, sticky="nw")
        ttk.Label(af, style="Hint.TLabel", justify="left", font=small,
                  text="XZQMC 文本100 M\nYDMJ 浮点16.2 M\nDH 整数16　 O").grid(
            row=r, column=1, sticky="nw")
        r += 1
        af.rowconfigure(r, weight=1)

        self.ent["DKDM"].trace_add("write", lambda *a: self._name_follow())

        vf = ttk.LabelFrame(body, text=" 图形预览 ", padding=(6, 6, 6, 6))
        vf.grid(row=0, column=2, sticky="nsew")
        vf.columnconfigure(0, weight=1)
        vf.rowconfigure(0, weight=1)
        self.canvas = tk.Canvas(vf, width=250, height=230, bg="#ffffff",
                                highlightthickness=1, highlightbackground="#e5e7eb")
        self.canvas.grid(row=0, column=0, sticky="nsew")
        self.lbl_geom = ttk.Label(vf, text="—", style="Hint.TLabel", justify="left")
        self.lbl_geom.grid(row=1, column=0, sticky="w", pady=(6, 0))

        # ---- output
        of = ttk.LabelFrame(root, text=" 输出 ", padding=(10, 6, 10, 8))
        of.grid(row=3, column=0, sticky="ew", pady=(8, 0))
        of.columnconfigure(1, weight=1)

        ttk.Label(of, text="保存到").grid(row=0, column=0, padx=(0, 6))
        self.var_dir = tk.StringVar()
        ttk.Entry(of, textvariable=self.var_dir).grid(row=0, column=1, sticky="ew")
        ttk.Button(of, text="浏览…", command=self._choose_dir).grid(row=0, column=2, padx=(6, 0))

        line2 = ttk.Frame(of)
        line2.grid(row=1, column=0, columnspan=3, sticky="ew", pady=(6, 0))
        ttk.Label(line2, text="文件名").pack(side="left")
        self.var_name = tk.StringVar()
        ttk.Entry(line2, textvariable=self.var_name, width=26).pack(side="left", padx=(6, 14))
        self.var_zip = tk.BooleanVar(value=True)
        self._check(line2, "打包 zip", self.var_zip).pack(side="left")
        self.var_meta = tk.BooleanVar(value=True)
        self._check(line2, "生成 .shp.xml 元数据",
                    self.var_meta).pack(side="left", padx=(10, 0))
        self.btn_run = ttk.Button(line2, text="生成矢量文件", style="Accent.TButton",
                                  command=self._run)
        self.btn_run.pack(side="right")
        self.btn_open = ttk.Button(line2, text="打开目录", command=self._open_dir,
                                   state="disabled")
        self.btn_open.pack(side="right", padx=(0, 8))

        self.line3 = ttk.Frame(of)
        self.line3.grid(row=2, column=0, columnspan=3, sticky="ew", pady=(6, 0))
        ttk.Label(self.line3, text="多地块输出").pack(side="left")
        self.var_split = tk.BooleanVar(value=False)
        ttk.Radiobutton(self.line3, text="合并为一个文件（多要素）", value=False,
                        variable=self.var_split).pack(side="left", padx=(6, 0))
        ttk.Radiobutton(self.line3, text="每个地块单独一个文件", value=True,
                        variable=self.var_split).pack(side="left", padx=(12, 0))
        ttk.Button(self.line3, text="核对各地块属性",
                   command=self._show_plot_table).pack(side="right")
        self.line3.grid_remove()

        lf = ttk.LabelFrame(root, text=" 运行日志 ", padding=(8, 4, 8, 6))
        lf.grid(row=4, column=0, sticky="ew", pady=(8, 0))
        lf.columnconfigure(0, weight=1)
        self.log = tk.Text(lf, height=5, wrap="word", font=("Consolas", 9),
                           relief="solid", borderwidth=1, state="disabled")
        self.log.grid(row=0, column=0, sticky="ew")
        for tag, colour in (("ok", "#137333"), ("err", "#b91c1c"),
                            ("warn", "#b45309"), ("dim", "#6b7280")):
            self.log.tag_configure(tag, foreground=colour)

        self.bind("<Control-o>", lambda e: self._import_file())
        self.bind("<Control-Return>", lambda e: self._run())

    # ------------------------------------------------------------------- crs
    def _on_crsmode(self):
        self.crs["mode"] = self.var_crsmode.get()
        if self.crs["mode"] == "manual" and not self.crs.get("zone"):
            self.crs["zone"] = 39
        self._refresh_all()

    def _choose_crs(self):
        dlg = CrsDialog(self, self.crs)
        self.wait_window(dlg)
        if dlg.result:
            self.crs.update(dlg.result)
            self.var_crsmode.set(self.crs["mode"])
            self._refresh_all()

    def _show_about(self):
        dlg = AboutDialog(self)
        self.wait_window(dlg)

    def _resolved_crs(self, points):
        """(ell, width, zone, cm, prefix, name, epsg); zone None when unknown."""
        ell = self.crs.get("ell", "CGCS2000")
        width = int(self.crs.get("width", 3))
        prefix = bool(self.crs.get("prefix", True))
        zone = self.crs.get("zone") if self.crs.get("mode") == "manual" else None
        if zone is None:
            zone = self._guess_zone(points, width)
        if zone is None:
            return ell, width, None, None, prefix, None, None
        cm = geo.central_meridian(zone, width)
        name = geo.prj_name(ell, width, zone, prefix, cm)
        code = geo.epsg_code(ell, width, zone, prefix)
        return ell, width, zone, cm, prefix, name, code

    def _guess_zone(self, points, width):
        if not points:
            return None
        if self.var_mode.get() == "geo":
            lon = sum(p[1] if core.looks_lon_lat_swapped(points) else p[0]
                      for p in points) / len(points)
            return geo.zone_of(lon, width) if 70 <= lon <= 140 else None
        for v in (points[0][0], points[0][1]):
            if abs(v) >= 1e7:
                return int(abs(v) // 1e6)
        return None

    # --------------------------------------------------------------- helpers
    def _parse(self):
        return parsers.parse_coord_text(self.txt.get("1.0", "end"))

    # -------------------------------------------------------------- 多地块
    def _multi(self):
        return len(self.plots) > 1

    def _plot_label(self, i):
        return "%d/%d · %s" % (i + 1, len(self.plots),
                               self.plots[i].get("name") or "地块")

    def _refresh_plot_bar(self):
        if not self._multi():
            self.plot_bar.grid_remove()
            self.lbl_plot.grid_remove()
            self.line3.grid_remove()
            return
        self.plot_bar.grid()
        self.lbl_plot.grid()
        self.line3.grid()
        self.cmb_plot.configure(values=[self._plot_label(i)
                                        for i in range(len(self.plots))])
        self.cmb_plot.current(self.cur)
        points, _ = self._parse()
        self.lbl_plot.configure(
            text="共 %d 个地块，正在编辑第 %d 个（%d 点）· 切换时自动保存已填属性"
                 % (len(self.plots), self.cur + 1, len(points)))

    def _store_plot(self):
        """把界面上的坐标与属性存回当前地块。"""
        if not self.plots:
            return
        p = self.plots[self.cur]
        p["text"] = self.txt.get("1.0", "end").rstrip("\n")
        p["attrs"] = dict((k, v.get().strip()) for k, v in self.ent.items())
        p["auto_area"] = bool(self.var_auto_area.get())

    def _load_plot(self, idx):
        if not self.plots:
            return
        idx = max(0, min(idx, len(self.plots) - 1))
        self._switching = True
        self.cur = idx
        p = self.plots[idx]
        self.txt.delete("1.0", "end")
        self.txt.insert("1.0", p.get("text", ""))
        for key, var in self.ent.items():
            var.set(p.get("attrs", {}).get(key, ""))
        self.var_auto_area.set(p.get("auto_area", False))
        self.wid["YDMJ"].configure(
            state="readonly" if self.var_auto_area.get() else "normal")
        self._switching = False
        self._refresh_all()

    def _on_plot_pick(self, event=None):
        idx = self.cmb_plot.current()
        if idx < 0 or idx == self.cur:
            return
        self._store_plot()
        self._load_plot(idx)

    def _step_plot(self, delta):
        if not self._multi():
            return
        self._store_plot()
        self._load_plot((self.cur + delta) % len(self.plots))

    def _enter_multi(self, items):
        """items: [{"name", "text", "attrs"}] —— 进入多地块模式。"""
        auto = bool(self.var_auto_area.get())
        if items and not any((it.get("attrs") or {}).get("YDMJ") for it in items):
            # 表里没带面积列时，多地块默认各自取图形面积，省得逐个手填
            auto = True
            self.var_auto_area.set(True)
        self.plots = []
        for it in items:
            attrs = dict((f[0], "") for f in shpio.FIELD_SPEC)
            attrs.update(it.get("attrs") or {})
            self.plots.append({"name": it.get("name", ""),
                               "text": it.get("text", ""),
                               "attrs": attrs,
                               "auto_area": auto})
        self.cur = 0
        self._load_plot(0)

    def _exit_multi(self):
        self.plots = []
        self.cur = 0
        self._refresh_plot_bar()

    def _show_plot_table(self):
        """各地块属性一览，缺项标红，方便批量核对。"""
        if not self._multi():
            return
        self._store_plot()
        dlg = tk.Toplevel(self)
        dlg.title("各地块属性核对")
        dlg.transient(self)
        dlg.resizable(True, True)
        bg = dlg.cget("bg")
        wrap = ttk.Frame(dlg, padding=10)
        wrap.pack(fill="both", expand=True)

        cols = ("no", "name", "DKMC", "DKDM", "XZQDM", "XZQMC", "YDMJ", "area", "pts")
        heads = ("#", "工作表", "地块名称", "地块代码", "行政区代码",
                 "行政区名称", "地块面积", "图形面积", "点数")
        widths = (32, 90, 130, 132, 112, 122, 90, 90, 52)
        tv = ttk.Treeview(wrap, columns=cols, show="headings", height=min(14, len(self.plots)))
        for c, h, w in zip(cols, heads, widths):
            tv.heading(c, text=h)
            tv.column(c, width=w, anchor="w" if c in ("name", "DKMC", "DKDM", "XZQMC") else "center")
        tv.tag_configure("bad", foreground="#b91c1c")
        tv.tag_configure("good", foreground="#111827")
        for i, p in enumerate(self.plots):
            a = p.get("attrs", {})
            pts, _ = parsers.parse_coord_text(p.get("text", ""))
            area = self._preview_area(pts)
            missing = any(not a.get(k) for k in ("DKMC", "DKDM", "XZQDM", "XZQMC"))
            if not a.get("YDMJ") and not p.get("auto_area"):
                missing = True
            tv.insert("", "end", tags=("bad" if missing else "good",), values=(
                i + 1, p.get("name", ""), a.get("DKMC", ""), a.get("DKDM", ""),
                a.get("XZQDM", ""), a.get("XZQMC", ""),
                "自动" if p.get("auto_area") else a.get("YDMJ", ""),
                "%.2f" % area if area else "—", len(pts)))
        tv.pack(fill="both", expand=True)

        bar = ttk.Frame(wrap)
        bar.pack(fill="x", pady=(8, 2))
        ttk.Label(bar, text="红色行表示还有必填项没填，关闭后切到该地块补填。",
                  style="Hint.TLabel").pack(side="left")
        ttk.Button(bar, text="关闭", width=8, command=dlg.destroy).pack(side="right")
        dlg.update_idletasks()
        dlg.geometry("+%d+%d" % (self.winfo_rootx() + 160, self.winfo_rooty() + 120))
        dlg.grab_set()

    def _refresh_all(self):
        self._refresh_crs_label()
        self._refresh_coord_stat()
        self._draw_preview()
        self._sync_auto_area()
        self._refresh_plot_bar()

    def _refresh_crs_label(self):
        points, _ = self._parse()
        ell, width, zone, cm, prefix, name, code = self._resolved_crs(points)
        if zone is None:
            self.lbl_crs.configure(
                text="尚未确定坐标系 —— 请先输入坐标，或点「选择坐标系…」手动指定",
                style="Warn.TLabel")
            return
        manual = self.crs.get("mode") == "manual"
        self.lbl_crs.configure(
            text="%s   ·   中央经线 %g°%s%s" % (
                name.replace("_", " "), cm,
                ("   ·   EPSG:%d" % code) if code else "",
                "" if manual else "   ·   自动取带号"),
            style="Proj.TLabel")
        self.ent["DH"].set(str(zone))

    def _refresh_coord_stat(self):
        points, skipped = self._parse()
        if not points:
            self.lbl_stat.configure(text="尚未输入坐标", style="Hint.TLabel")
            self.lbl_order.configure(text="")
            return
        if self.var_mode.get() == "geo":
            self.lbl_order.configure(text="列序：经度, 纬度")
        else:
            order = core.detect_order_majority(points)
            self.lbl_order.configure(
                text="列序：北 X, 东 Y" if order == "NE" else "列序：东 X, 北 Y")
        text = "已识别 %d 个点" % len(points)
        if self._multi():
            text = "第 %d/%d 个地块 · %d 个点" % (
                self.cur + 1, len(self.plots), len(points))
        if skipped:
            text += "  ·  跳过 %d 行无法识别的内容" % len(skipped)
        self.lbl_stat.configure(text=text, style="OK.TLabel")

    def _name_follow(self):
        if self._name_auto and not self._multi():
            self.var_name.set(self.ent["DKDM"].get().strip())

    def _toggle_area(self):
        auto = self.var_auto_area.get()
        self.wid["YDMJ"].configure(state="readonly" if auto else "normal")
        if self.plots:
            self.plots[self.cur]["auto_area"] = auto
        if auto:
            self._sync_auto_area()
        else:
            self.ent["YDMJ"].set("")

    def _preview_area(self, points):
        """按当前坐标系把坐标换算成平面米制后求面积，供「自动」勾选时显示。"""
        if len(points) < 3:
            return None
        ell, width, zone, cm, prefix, name, code = self._resolved_crs(points)
        if zone is None:
            return None
        try:
            if self.var_mode.get() == "geo":
                pts = core.geo_to_xy(points, lon_first=True)
                if core.looks_lon_lat_swapped(pts):
                    pts = [(b, a) for a, b in pts]
                proj_pts, _, _, _ = core.project_points(pts, ell, width, zone, prefix)
            else:
                proj_pts = core.swap_to_xy(points, core.detect_order_majority(points))
            area = abs(shpio.signed_area(proj_pts))
            return area if area > 0 else None
        except Exception:
            return None

    def _sync_auto_area(self):
        if not self.var_auto_area.get():
            return
        points, _ = self._parse()
        area = self._preview_area(points)
        self.ent["YDMJ"].set("%.2f" % area if area is not None else "")

    # --------------------------------------------------------------- actions
    def _import_file(self):
        path = filedialog.askopenfilename(
            title="选择坐标表格",
            initialdir=self._last_dir or os.path.dirname(os.path.abspath(__file__)),
            filetypes=[("Excel / CSV", "*.xls *.xlsx *.csv *.txt"), ("所有文件", "*.*")])
        if not path:
            return
        self._last_dir = os.path.dirname(path)
        try:
            parsed = []
            for name, header, rows in parsers.read_sheets(path):
                i, j = parsers.pick_xy_columns(header, rows)
                lines = []
                for row in rows:
                    try:
                        lines.append("%s, %s" % (_fmt(parsers.to_number(row[i])),
                                                 _fmt(parsers.to_number(row[j]))))
                    except Exception:
                        continue
                if len(lines) >= 3:
                    parsed.append({"name": name, "header": header, "lines": lines,
                                   "cols": (i, j), "attrs": _sheet_attrs(header, rows)})

            if not parsed:
                messagebox.showwarning(
                    "没有找到坐标",
                    "该文件中未能识别出成对的坐标列（至少需要 3 行有效坐标）。")
                return

            if len(parsed) >= 2:
                items = []
                for it in parsed:
                    attrs = dict(it["attrs"])
                    if not attrs.get("DKMC"):
                        attrs["DKMC"] = it["name"]
                    items.append({"name": it["name"], "text": "\n".join(it["lines"]),
                                  "attrs": attrs})
                self._enter_multi(items)
                all_pts, _ = self._parse()
                self.var_mode.set(core.detect_mode(
                    [p for it in parsed
                     for p in parsers.parse_coord_text("\n".join(it["lines"]))[0]]))
                if not self.var_name.get().strip():
                    self.var_name.set(os.path.splitext(os.path.basename(path))[0])
                self._refresh_all()
                self._log("已导入 %d 个地块：%s" % (len(items), os.path.basename(path)), "ok")
                for it in parsed:
                    self._log("  · %s：%d 个点" % (it["name"], len(it["lines"])), "dim")
                self._log("  右侧可用 ◀ ▶ 切换地块，分别填写字段属性。", "dim")
                hit = [it["name"] for it in parsed if it["attrs"]]
                if hit:
                    self._log("  已从表中读取属性：%s" % "、".join(hit), "dim")
                return

            it = parsed[0]
            self._exit_multi()
            self.txt.delete("1.0", "end")
            self.txt.insert("1.0", "\n".join(it["lines"]))
            points, _ = self._parse()
            self.var_mode.set(core.detect_mode(points))
            for key, val in (it["attrs"] or {}).items():
                if key in self.ent and val:
                    self.ent[key].set(val)
            self._refresh_all()
            self._log("已导入 %d 个点：%s" % (len(it["lines"]), os.path.basename(path)), "ok")
            if it["header"]:
                i, j = it["cols"]
                hdr = it["header"]
                self._log("  选用列：%s / %s" % (hdr[i] if i < len(hdr) else str(i + 1),
                                             hdr[j] if j < len(hdr) else str(j + 1)), "dim")
            if it["attrs"]:
                self._log("  已从表中读取属性：%s" % "、".join(
                    shpio.FIELD_ALIAS.get(k, k) for k in it["attrs"]), "dim")
            if core.detect_mode(points) == "proj":
                self._log("  坐标看起来是平面坐标，请确认坐标系与带号是否正确。", "dim")
        except Exception as exc:
            messagebox.showerror("导入失败", "%s" % exc)
            self._log("导入失败：%s" % exc, "err")

    def _fill_demo(self, kind="geo"):
        """填入示例：经纬度 / 高斯-克吕格平面坐标（北 X, 东 Y）。"""
        self._exit_multi()
        if kind == "proj":
            demo = """4416400.000, 39449000.000
4416400.000, 39449210.000
4416610.000, 39449210.000
4416610.000, 39449000.000"""
            self.var_mode.set("proj")
            self._log("已填入平面坐标示例：北 X, 东 Y，东坐标带 39 带号前缀"
                      "（中央经线 117°，EPSG:4527）。示例数据为虚拟，仅演示格式。", "dim")
        else:
            demo = """116.40000000, 39.90000000
116.40180000, 39.90000000
116.40180000, 39.89860000
116.40000000, 39.89860000"""
            self.var_mode.set("geo")
            self._log("已填入经纬度示例：经度, 纬度（按经度自动取带号）。"
                      "示例数据为虚拟，仅演示格式。", "dim")
        self.txt.delete("1.0", "end")
        self.txt.insert("1.0", demo)
        self._refresh_all()

    def _open_demo_table(self):
        """打开随程序附带的省系统示范表格（交给 Excel / WPS 显示）。"""
        src = res_path("assets", "demo_table.xls")
        if not os.path.exists(src):
            messagebox.showwarning(
                "找不到示范表格",
                "安装包里缺少示范表格文件，请重新下载完整版本。")
            return
        target = os.path.join(os.path.dirname(self._config_path()), "示范表格.xls")
        try:
            if not os.path.exists(target):
                shutil.copyfile(src, target)
        except OSError:
            target = src
        try:
            os.startfile(target)
            self._log("已打开示范表格：%s" % target, "dim")
        except Exception as exc:
            messagebox.showerror(
                "打不开示范表格",
                "无法调用系统默认程序打开：\n%s\n\n%s" % (target, exc))

    def _clear_coords(self):
        self._exit_multi()
        self.txt.delete("1.0", "end")
        self._refresh_all()

    def _reverse_points(self):
        points, _ = self._parse()
        if len(points) < 3:
            return
        points.reverse()
        self.txt.delete("1.0", "end")
        self.txt.insert("1.0", "\n".join("%s, %s" % (_fmt(a), _fmt(b)) for a, b in points))
        self._refresh_all()
        self._log("已反转点序", "dim")

    def _choose_dir(self):
        path = filedialog.askdirectory(
            title="选择输出目录",
            initialdir=self.var_dir.get() or self._last_dir or
            os.path.dirname(os.path.abspath(__file__)))
        if path:
            self.var_dir.set(path)
            self._last_dir = path

    def _open_dir(self):
        target = self.var_dir.get().strip()
        if target and os.path.isdir(target):
            os.startfile(target)

    # --------------------------------------------------------------- preview
    def _preview_sets(self):
        """当前要预览的全部面：多地块时把所有地块都画出来。"""
        if not self._multi():
            pts, _ = self._parse()
            return [pts] if pts else []
        out = []
        for i, p in enumerate(self.plots):
            text = (self.txt.get("1.0", "end") if i == self.cur
                    else p.get("text", ""))
            pts, _ = parsers.parse_coord_text(text)
            if len(pts) >= 3:
                out.append(pts)
        return out

    def _draw_preview(self):
        c = self.canvas
        c.delete("all")
        sets = self._preview_sets()
        if not sets or sum(len(s) for s in sets) < 3:
            c.create_text(125, 105, text="输入坐标后显示预览", fill="#9ca3af")
            self.lbl_geom.configure(text="—")
            return
        try:
            if self.var_mode.get() == "geo":
                all_pts = [p for s in sets for p in s]
                ell, width, zone, cm, prefix, _, _ = self._resolved_crs(all_pts)
                if zone is None:
                    raise ValueError("no zone")
                proj, zone, cm = geo.make_projection(ell, 0, width, zone, prefix)
                rings = []
                for s in sets:
                    ll = ([(b, a) for a, b in s]
                          if core.looks_lon_lat_swapped(s) else s)
                    rings.append([proj.forward(lon, lat) for lon, lat in ll])
            else:
                rings = [core.swap_to_xy(s, core.detect_order_majority(s))
                         for s in sets]
        except Exception:
            c.create_text(125, 105, text="坐标无法投影", fill="#b91c1c")
            self.lbl_geom.configure(text="—")
            return

        xs = [p[0] for r in rings for p in r]
        ys = [p[1] for r in rings for p in r]
        w, h, pad = 250, 230, 24
        dx = max(max(xs) - min(xs), 1e-9)
        dy = max(max(ys) - min(ys), 1e-9)
        scale = min((w - 2 * pad) / dx, (h - 2 * pad) / dy)
        ox = (w - dx * scale) / 2 - min(xs) * scale
        oy = (h - dy * scale) / 2 + max(ys) * scale

        palette = (("#dbeafe", "#1d4ed8"), ("#dcfce7", "#15803d"),
                   ("#fef3c7", "#b45309"), ("#ede9fe", "#6d28d9"),
                   ("#fee2e2", "#b91c1c"))
        active = self.cur if self._multi() else 0
        for i, ring in enumerate(rings):
            fill, line = palette[i % len(palette)]
            flat = []
            for x, y in ring:
                flat.extend((ox + x * scale, oy - y * scale))
            c.create_polygon(flat, fill=fill, outline=line, width=2)
            if self._multi():
                cx = sum(flat[0::2]) / (len(flat) // 2)
                cy = sum(flat[1::2]) / (len(flat) // 2)
                c.create_text(cx, cy, text=str(i + 1), fill="#111827",
                              font=("Microsoft YaHei UI", 9, "bold"))
            if i == active:
                c.create_oval(flat[0] - 4, flat[1] - 4, flat[0] + 4, flat[1] + 4,
                              fill="#dc2626", outline="")
            if not self._multi():
                for k, (px, py) in enumerate(zip(flat[0::2], flat[1::2])):
                    if k:
                        c.create_oval(px - 2, py - 2, px + 2, py + 2,
                                      fill="#1d4ed8", outline="")
        c.create_text(8, 8, text="● 起点", anchor="nw", fill="#dc2626",
                      font=("Microsoft YaHei UI", 8))

        areas = [abs(shpio.signed_area(r)) for r in rings]
        if self._multi():
            k = min(active, len(areas) - 1)
            self.lbl_geom.configure(
                text="共 %d 块 · 合计 %.2f m²\n当前第 %d 块 %.2f m²"
                     % (len(rings), sum(areas), k + 1, areas[k]))
        else:
            self.lbl_geom.configure(text="面积 %.2f m²\n周长 %.2f m\n顶点 %d"
                                         % (areas[0], shpio.ring_length(rings[0]),
                                            len(rings[0])))

    # ------------------------------------------------------------------- run
    def _run(self):
        self.btn_run.configure(state="disabled")
        try:
            self._do_run()
        except Exception as exc:
            messagebox.showerror("生成失败", "%s" % exc)
            self._log("生成失败：%s" % exc, "err")
        finally:
            self.btn_run.configure(state="normal")

    def _do_run(self):
        if self._multi():
            self._do_run_multi()
            return
        points, skipped = self._parse()
        if len(points) < 3:
            raise ValueError("坐标点不足 3 个（当前 %d 个），请检查输入" % len(points))
        out_dir = self.var_dir.get().strip()
        if not out_dir:
            raise ValueError("请先选择输出目录")
        name = "".join(ch for ch in (self.var_name.get().strip()
                                     or self.ent["DKDM"].get().strip())
                       if ch not in '\\/:*?"<>|').strip()
        if not name:
            raise ValueError("请填写文件名")

        ell, width, zone, cm, prefix, crs_name, code = self._resolved_crs(points)
        if zone is None:
            raise ValueError("无法确定坐标系带号，请点「选择坐标系…」手动指定")

        attrs = {
            "DKMC": self.ent["DKMC"].get().strip(),
            "DKDM": self.ent["DKDM"].get().strip(),
            "XZQDM": self.ent["XZQDM"].get().strip(),
            "XZQMC": self.ent["XZQMC"].get().strip(),
            "DH": str(zone),
            "YDMJ": "auto" if self.var_auto_area.get() else self.ent["YDMJ"].get().strip(),
        }
        if not attrs["DKDM"]:
            attrs["DKDM"] = name
        if attrs["DH"] and not attrs["DH"].isdigit():
            raise ValueError("带号 DH 必须是数字")

        # 按省系统验收表校验：M 为必填，O 为可选
        for key, required in shpio.FIELD_REQUIRED.items():
            if required and not attrs.get(key):
                alias = shpio.FIELD_ALIAS.get(key, key)
                raise ValueError("「%s」（%s）为必填项，请填写" % (alias, key))
        if attrs["XZQDM"] and len(attrs["XZQDM"]) != 12:
            raise ValueError("行政区代码 XZQDM 必须为 12 位（当前 %d 位）" % len(attrs["XZQDM"]))
        if attrs["XZQDM"] and not attrs["XZQDM"].isdigit():
            raise ValueError("行政区代码 XZQDM 只能是数字")

        # 面积：手动填写时必须是不大于 0 的正数，规范要求 2 位小数
        if attrs["YDMJ"] != "auto":
            try:
                area_val = float(attrs["YDMJ"])
            except ValueError:
                raise ValueError("地块面积 YDMJ 必须是数字（单位 m²），"
                                 "或勾选「取图形面积」自动计算")
            if area_val <= 0:
                raise ValueError("地块面积 YDMJ 必须大于 0")
            attrs["YDMJ"] = round(area_val, 2)

        report = core.build(
            out_dir, name, points, mode=self.var_mode.get(), ell_key=ell, width=width,
            zone=zone, prefix=prefix,
            order=core.detect_order_majority(points), attrs=attrs,
            close_duplicate=bool(self.var_close.get()),
            write_metadata=bool(self.var_meta.get()),
            make_zip=bool(self.var_zip.get()))

        self._log("", None)
        self._log("生成成功 → %s" % os.path.join(out_dir, name), "ok")
        self._log("  坐标系：%s  ·  中央经线 %g°%s" %
                  (crs_name, cm, ("  ·  EPSG:%d" % code) if code else ""), "dim")
        self._log("  图形面积 %.2f m²  ·  周长 %.2f m  ·  顶点 %d 个  ·  输入方式 %s" %
                  (report["area"], report["length"], report["points_out"], report["mode"]), "dim")
        if attrs["YDMJ"] == "auto":
            self._log("  地块面积 YDMJ：取图形面积（自动）", "dim")
        else:
            note = ""
            if abs(float(attrs["YDMJ"]) - report["area"]) > 0.005:
                note = "　与图形面积相差 %+.2f m²" % (float(attrs["YDMJ"]) - report["area"])
            self._log("  地块面积 YDMJ：手填 %.2f m²%s" % (float(attrs["YDMJ"]), note), "dim")
        self._log("  文件：%s" % "、".join(report["files"]), "dim")
        for note in report["notes"]:
            self._log("  " + note, "warn")
        if skipped:
            self._log("  已跳过 %d 行无法识别的内容" % len(skipped), "dim")

        self.btn_open.configure(state="normal")
        self._save_config()

    def _check_attrs(self, attrs, label=""):
        """必填与格式校验，返回规范化后的属性 dict。"""
        a = dict(attrs)
        for key, required in shpio.FIELD_REQUIRED.items():
            if required and not a.get(key):
                raise ValueError("%s的「%s」（%s）为必填项，请填写"
                                 % (label, shpio.FIELD_ALIAS.get(key, key), key))
        if a.get("XZQDM") and len(a["XZQDM"]) != 12:
            raise ValueError("%s的行政区代码 XZQDM 必须为 12 位（当前 %d 位）"
                             % (label, len(a["XZQDM"])))
        if a.get("XZQDM") and not a["XZQDM"].isdigit():
            raise ValueError("%s的行政区代码 XZQDM 只能是数字" % label)
        if a.get("YDMJ") != "auto":
            try:
                val = float(a["YDMJ"])
            except (TypeError, ValueError):
                raise ValueError("%s的地块面积 YDMJ 必须是数字（m²），"
                                 "或勾选「取图形面积」自动计算" % label)
            if val <= 0:
                raise ValueError("%s的地块面积 YDMJ 必须大于 0" % label)
            a["YDMJ"] = round(val, 2)
        return a

    def _do_run_multi(self):
        self._store_plot()
        out_dir = self.var_dir.get().strip()
        if not out_dir:
            raise ValueError("请先选择输出目录")
        split = bool(self.var_split.get())
        name = "".join(ch for ch in (self.var_name.get().strip()
                                     or self.plots[0].get("name") or "地块")
                       if ch not in '\\/:*?"<>|').strip()
        if not name:
            raise ValueError("请填写文件名")

        plots, all_pts = [], []
        for i, p in enumerate(self.plots):
            pts, _ = parsers.parse_coord_text(p.get("text", ""))
            if len(pts) < 3:
                raise ValueError("第 %d 个地块（%s）只有 %d 个点，至少需要 3 个"
                                 % (i + 1, p.get("name") or "未命名", len(pts)))
            all_pts.extend(pts)
            raw = dict(p.get("attrs") or {})
            raw["YDMJ"] = "auto" if p.get("auto_area") else raw.get("YDMJ", "")
            plots.append({"name": p.get("name"), "points": pts, "attrs": raw})

        ell, width, zone, cm, prefix, crs_name, code = self._resolved_crs(all_pts)
        if zone is None:
            raise ValueError("无法确定坐标系带号，请点「选择坐标系…」手动指定")

        for i, pl in enumerate(plots):
            pl["attrs"] = self._check_attrs(
                pl["attrs"], "第 %d 个地块（%s）" % (i + 1, pl["name"] or "未命名"))
            pl["attrs"]["DH"] = str(zone)

        report = core.build_multi(
            out_dir, name, plots, mode=self.var_mode.get(), ell_key=ell, width=width,
            zone=zone, prefix=prefix, order=core.detect_order_majority(all_pts),
            split=split, close_duplicate=bool(self.var_close.get()),
            write_metadata=bool(self.var_meta.get()),
            make_zip=bool(self.var_zip.get()))

        self._log("", None)
        self._log("生成成功 · %d 个地块%s → %s" % (
            report["count"], "，每块单独一套文件" if split else "，合并为一个文件",
            out_dir), "ok")
        self._log("  坐标系：%s  ·  中央经线 %g°%s" % (
            crs_name, cm, ("  ·  EPSG:%d" % code) if code else ""), "dim")
        for r in report["plots"]:
            target = ("文件 %s" % r["base"]) if split else ("要素 %d" % r["index"])
            self._log("  %d. %s：%.2f m² · %d 顶点 · %s" % (
                r["index"], r["name"], r["area"], r["vertices"], target),
                "warn" if r["note"] else "dim")
            if r["note"]:
                self._log("     ⚠ " + r["note"], "warn")
        self._log("  合计 %.2f m²" % sum(r["area"] for r in report["plots"]), "dim")
        self._log("  文件：%s" % "、".join(report["files"]), "dim")
        for note in report["notes"]:
            self._log("  " + note, "warn")

        self.btn_open.configure(state="normal")
        self._save_config()

    # ------------------------------------------------------------------- log
    def _log(self, message, tag=None):
        self.log.configure(state="normal")
        self.log.insert("end", message + "\n", tag)
        self.log.see("end")
        self.log.configure(state="disabled")

    # ---------------------------------------------------------------- config
    def _config_path(self):
        base = (os.path.dirname(sys.executable) if getattr(sys, "frozen", False)
                else os.path.dirname(os.path.abspath(__file__)))
        return os.path.join(base, CONFIG_NAME)

    def _load_config(self):
        try:
            with open(self._config_path(), "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}

    def _apply_config(self):
        c = self.cfg or {}
        first = not c
        self.crs = {
            "mode": c.get("crs_mode", "auto"),
            "ell": c.get("crs_ell", "CGCS2000"),
            "width": int(c.get("crs_width", 3)),
            "zone": int(c.get("crs_zone", 39)),
            "prefix": bool(c.get("crs_prefix", True)),
        }
        self.var_crsmode.set(self.crs["mode"])
        self.var_close.set(c.get("close_dup", True))
        self.var_zip.set(c.get("zip", True))
        self.var_meta.set(c.get("meta", True))
        self.var_auto_area.set(c.get("auto_area", False))
        self.var_split.set(c.get("split", False))
        self.var_dir.set(c.get("out_dir", ""))
        self.var_mode.set(c.get("input_mode", "geo"))
        self._name_auto = True
        self.var_name.set(self.ent["DKDM"].get())
        self._toggle_area()
        if c.get("out_dir"):
            self._last_dir = c["out_dir"]
        if first:
            self._log("首次使用：请在右侧填写地块属性后再生成。", "dim")
        self._log("就绪。可粘贴坐标，或点「导入 Excel / CSV…」载入表格。", "dim")
        self._log("坐标系默认「自动识别」，也可点「选择坐标系…」手动指定。", "dim")

    def _save_config(self):
        data = {
            "crs_mode": self.crs.get("mode", "auto"),
            "crs_ell": self.crs.get("ell", "CGCS2000"),
            "crs_width": int(self.crs.get("width", 3)),
            "crs_zone": int(self.crs.get("zone", 39)),
            "crs_prefix": bool(self.crs.get("prefix", True)),
            "close_dup": bool(self.var_close.get()),
            "zip": bool(self.var_zip.get()),
            "meta": bool(self.var_meta.get()),
            "auto_area": bool(self.var_auto_area.get()),
            "split": bool(self.var_split.get()),
            "out_dir": self.var_dir.get(),
            "input_mode": self.var_mode.get(),
        }
        try:
            with open(self._config_path(), "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    def _on_close(self):
        self._save_config()
        self.destroy()


def selftest():
    """无界面自检：读到坐标 → 生成 → 回读校验，结果写入 selftest_report.txt。"""
    import tempfile
    base = os.path.dirname(sys.executable) if getattr(sys, "frozen", False) \
        else os.path.dirname(os.path.abspath(__file__))
    work = os.path.join(base, "_selftest")
    os.makedirs(work, exist_ok=True)
    lines = []
    try:
        args = [a for a in sys.argv[1:] if not a.startswith("-")]
        if args and os.path.isfile(args[0]):
            header, rows = parsers.read_table(args[0])
            i, j = parsers.pick_xy_columns(header, rows)
            pts = [(parsers.to_number(r[i]), parsers.to_number(r[j])) for r in rows]
            mode = core.detect_mode(pts)
            lines.append("数据源: %s  点 %d  类型 %s" % (args[0], len(pts), mode))
        else:
            pts = [(120.1000, 30.2000), (120.1018, 30.2000),
                   (120.1018, 30.1986), (120.1000, 30.1986)]
            mode = "geo"
            lines.append("数据源: 内置示例  点 %d" % len(pts))
        rep = core.build(work, "selftest", pts, mode=mode, ell_key="CGCS2000",
                         width=3, zone=39, prefix=True,
                         order=core.detect_order_majority(pts),
                         attrs={"DKMC": "示例地块", "DKDM": "00000000000000",
                                "XZQDM": "000000000000", "XZQMC": "示例行政区",
                                "DH": "39", "YDMJ": "auto"})
        lines.append("面积 %.3f m2  周长 %.3f m  顶点 %d" %
                     (rep["area"], rep["length"], rep["points_out"]))
        lines.append("坐标系 %s  EPSG:%s" % (geo.prj_name("CGCS2000", 3, 39, True), rep["epsg"]))
        lines.append("文件 " + ", ".join(sorted(os.listdir(work))))
        for res in ("wx.png", "ali.png"):
            p = res_path("assets", res)
            lines.append("打赏图 %s：%s" % (res, "已打包" if os.path.exists(p) else "缺失"))
        dbf = open(os.path.join(work, "selftest.dbf"), "rb").read()
        n = int.from_bytes(dbf[4:8], "little")
        hlen = int.from_bytes(dbf[8:10], "little")
        lines.append("DBF 记录数 %d  头长 %d  总字节 %d" % (n, hlen, len(dbf)))
        prj = open(os.path.join(work, "selftest.prj"), encoding="utf-8").read()
        lines.append("PRJ " + prj[:80])
        lines.append("结果 OK")
    except Exception as exc:
        import traceback
        lines.append("失败: %s" % exc)
        lines.append(traceback.format_exc())
    with open(os.path.join(base, "selftest_report.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines))


def main():
    if "--selftest" in sys.argv:
        selftest()
        return
    try:
        from ctypes import windll
        windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass
    app = App()
    app.mainloop()


if __name__ == "__main__":
    main()
