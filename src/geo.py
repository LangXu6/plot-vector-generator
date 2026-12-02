# -*- coding: utf-8 -*-
"""Gauss-Kruger (Transverse Mercator) projection, pure stdlib.

Implements the Kruger n-series exactly as used by PROJ/ArcGIS for
CGCS2000 / Xian80 / Beijing54 Gauss-Kruger zones.
Accuracy: sub-millimetre within a 3-degree zone.
"""
import math


class Ellipsoid:
    def __init__(self, key, name, a, invf, datum, geogcs):
        self.key = key
        self.name = name
        self.a = a
        self.invf = invf
        self.f = 1.0 / invf
        self.b = a * (1.0 - self.f)
        self.e2 = self.f * (2.0 - self.f)
        self.datum = datum
        self.geogcs = geogcs


ELLIPSOIDS = {
    "CGCS2000": Ellipsoid(
        "CGCS2000", "CGCS2000", 6378137.0, 298.257222101,
        "D_China_2000", "GCS_China_Geodetic_Coordinate_System_2000"),
    "XIAN80": Ellipsoid(
        "XIAN80", "Xian_1980", 6378140.0, 298.257,
        "D_Xian_1980", "GCS_Xian_1980"),
    "BEIJING54": Ellipsoid(
        "BEIJING54", "Beijing_1954", 6378245.0, 298.3,
        "D_Beijing_1954", "GCS_Beijing_1954"),
}


class GaussKruger:
    """Transverse Mercator with the Kruger n-series (order 3)."""

    def __init__(self, ell, lon0_deg, k0=1.0, false_easting=500000.0,
                 false_northing=0.0):
        self.ell = ell
        self.lon0 = float(lon0_deg)
        self.k0 = float(k0)
        self.fe = float(false_easting)
        self.fn = float(false_northing)
        n = ell.f / (2.0 - ell.f)
        self.n = n
        self.A = ell.a / (1.0 + n) * (1.0 + n ** 2 / 4.0 + n ** 4 / 64.0 + n ** 6 / 256.0)
        self.alpha = (
            n / 2.0 - 2.0 * n ** 2 / 3.0 + 5.0 * n ** 3 / 16.0,
            13.0 * n ** 2 / 48.0 - 3.0 * n ** 3 / 5.0,
            61.0 * n ** 3 / 240.0,
        )
        self.beta = (
            n / 2.0 - 2.0 * n ** 2 / 3.0 + 37.0 * n ** 3 / 96.0,
            n ** 2 / 48.0 + n ** 3 / 15.0,
            17.0 * n ** 3 / 480.0,
        )
        self.delta = (
            2.0 * n - 2.0 * n ** 2 / 3.0 - 2.0 * n ** 3,
            7.0 * n ** 2 / 3.0 - 8.0 * n ** 3 / 5.0,
            56.0 * n ** 3 / 15.0,
        )

    # -- forward: geographic -> projected -------------------------------
    def forward(self, lon, lat):
        ell = self.ell
        lam = math.radians(lon - self.lon0)
        phi = math.radians(lat)
        s = math.sin(phi)
        t = math.sinh(math.atanh(s) - (2.0 * math.sqrt(self.n) / (1.0 + self.n))
                      * math.atanh((2.0 * math.sqrt(self.n) / (1.0 + self.n)) * s))
        xi_p = math.atan2(t, math.cos(lam))
        eta_p = math.atanh(math.sin(lam) / math.sqrt(1.0 + t * t))
        x = self.fe + self.k0 * self.A * (
            eta_p + sum(self.alpha[j] * math.cos(2 * (j + 1) * xi_p)
                        * math.sinh(2 * (j + 1) * eta_p) for j in range(3)))
        y = self.fn + self.k0 * self.A * (
            xi_p + sum(self.alpha[j] * math.sin(2 * (j + 1) * xi_p)
                       * math.cosh(2 * (j + 1) * eta_p) for j in range(3)))
        return x, y

    # -- inverse: projected -> geographic -------------------------------
    def inverse(self, x, y):
        xi = (y - self.fn) / (self.k0 * self.A)
        eta = (x - self.fe) / (self.k0 * self.A)
        xi_p = xi - sum(self.beta[j] * math.sin(2 * (j + 1) * xi)
                        * math.cosh(2 * (j + 1) * eta) for j in range(3))
        eta_p = eta - sum(self.beta[j] * math.cos(2 * (j + 1) * xi)
                          * math.sinh(2 * (j + 1) * eta) for j in range(3))
        chi = math.asin(math.sin(xi_p) / math.cosh(eta_p))
        phi = chi + sum(self.delta[j] * math.sin(2 * (j + 1) * chi) for j in range(3))
        lam = math.atan2(math.sinh(eta_p), math.cos(xi_p))
        return math.degrees(lam) + self.lon0, math.degrees(phi)


def zone_of(lon, width=3):
    """Zone number for a longitude in a 3- or 6-degree Gauss-Kruger system."""
    if width == 6:
        return int(math.floor(lon / 6.0)) + 1
    return int(round(lon / 3.0))


def central_meridian(zone, width=3):
    if width == 6:
        return zone * 6 - 3
    return zone * 3


def make_projection(ell_key, lon, width=3, zone=None, prefix=True):
    """Build a projection definition from a representative longitude."""
    ell = ELLIPSOIDS[ell_key]
    if zone is None:
        zone = zone_of(lon, width)
    cm = central_meridian(zone, width)
    fe = zone * 1000000.0 + 500000.0 if prefix else 500000.0
    proj = GaussKruger(ell, cm, 1.0, fe, 0.0)
    return proj, zone, cm


def prj_name(ell_key, width=3, zone=None, prefix=True, cm=None):
    """ArcGIS-style dataset name, e.g. CGCS2000_3_Degree_GK_Zone_39."""
    ell = ELLIPSOIDS[ell_key]
    if cm is None:
        cm = central_meridian(zone, width)
    if width == 3:
        if prefix:
            return "%s_3_Degree_GK_Zone_%d" % (ell.name, zone)
        return "%s_3_Degree_GK_CM_%dE" % (ell.name, cm)
    if prefix:
        return "%s_GK_Zone_%d" % (ell.name, zone)
    return "%s_GK_CM_%dE" % (ell.name, cm)


def prj_wkt(ell_key, width=3, zone=None, prefix=True, cm=None, with_authority=False):
    """ESRI WKT that ArcGIS / 省系统 recognises."""
    ell = ELLIPSOIDS[ell_key]
    if cm is None:
        cm = central_meridian(zone, width)
    fe = zone * 1000000.0 + 500000.0 if prefix else 500000.0
    name = prj_name(ell_key, width, zone, prefix, cm)
    wkt = (
        'PROJCS["%s",GEOGCS["%s",DATUM["%s",SPHEROID["%s",%s,%s]],'
        'PRIMEM["Greenwich",0.0],UNIT["Degree",0.0174532925199433]],'
        'PROJECTION["Gauss_Kruger"],'
        'PARAMETER["False_Easting",%.1f],'
        'PARAMETER["False_Northing",0.0],'
        'PARAMETER["Central_Meridian",%.1f],'
        'PARAMETER["Scale_Factor",1.0],'
        'PARAMETER["Latitude_Of_Origin",0.0],UNIT["Meter",1.0]]'
        % (name, ell.geogcs, ell.datum, ell.name,
           ("%.1f" % ell.a), ("%.9f" % ell.invf).rstrip("0").rstrip("."), fe, cm)
    )
    code = epsg_code(ell_key, width, zone, prefix)
    if code and with_authority:
        wkt = wkt[:-1] + ',AUTHORITY["EPSG",%d]]' % code
    return wkt


_EPSG = {
    # (ellipsoid, width, prefix) -> (base, first_zone, last_zone); code = base + zone
    ("CGCS2000", 3, True): (4488, 25, 45),
    ("CGCS2000", 3, False): (4509, 25, 45),
    ("CGCS2000", 6, False): (4470, 13, 23),
    ("CGCS2000", 6, True): (4478, 13, 23),
}


def epsg_code(ell_key, width, zone, prefix):
    item = _EPSG.get((ell_key, width, prefix))
    if item is None or zone is None:
        return None
    base, lo, hi = item
    if not (lo <= zone <= hi):
        return None
    return base + zone
