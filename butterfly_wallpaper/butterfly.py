#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ASCII-анимация «Жизненный цикл бабочки» (бесшовный цикл для обоев).

Кокон висит на ветке -> созревает -> трескается -> появляется бабочка,
расправляет крылья -> плавно машет крыльями на ветке -> порхает по экрану ->
возвращается, складывает крылья -> её снова оплетает шёлк -> кокон.

Запуск в терминале (нужен терминал с truecolor: Windows Terminal, iTerm2,
Kitty, GNOME Terminal и т.п.):
    python butterfly.py

Экспорт в видео для живых обоев (Wallpaper Engine, Lively Wallpaper, ...):
    pip install numpy pillow imageio imageio-ffmpeg
    python butterfly.py --export butterfly.mp4 --size 2520x1680

Зависимости: numpy (обязательно); pillow, imageio, imageio-ffmpeg — только для экспорта.
"""
import argparse
import math
import os
import shutil
import sys
import time

import numpy as np

T = 40.0                 # длительность одного полного цикла, сек
TAU = 2.0 * math.pi

# Палитра символов от «пустого» к «плотному»
RAMP = " .,:;-~=+*o#%@"
CHARS = np.array(list(RAMP))
CI = {c: i for i, c in enumerate(RAMP)}


def W(k):
    """Угловая частота, кратная циклу -> анимация всегда бесшовная."""
    return TAU * k / T


def ss(a, b, x):
    """smoothstep (работает и для чисел, и для массивов)."""
    t = np.clip((x - a) / (b - a), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def M(a, b, t):
    """Смешивание цветов: a,b -> (...,3), t -> (...)."""
    a = np.asarray(a, float)
    b = np.asarray(b, float)
    return a + (b - a) * np.asarray(t, float)[..., None]


def fill(d, aa):
    """Покрытие (сглаженное) по знаковому расстоянию."""
    return np.clip(0.5 - d / aa, 0.0, 1.0)


def ellipse_sdf(x, y, rx, ry):
    return (np.hypot(x / rx, y / ry) - 1.0) * min(rx, ry)


def seg_dist(X, Y, ax, ay, bx, by):
    px, py = X - ax, Y - ay
    vx, vy = bx - ax, by - ay
    h = np.clip((px * vx + py * vy) / (vx * vx + vy * vy + 1e-9), 0, 1)
    return np.hypot(px - vx * h, py - vy * h), h


# ---------------- форма крыльев (полярные координаты от корня крыла) -------
def R_fore(phi):
    return 0.98 * np.exp(-((phi - 0.60) / 0.58) ** 4) * (0.9 + 0.1 * np.sin(phi * 2.6 + 0.4))


def R_hind(phi):
    r = 0.72 * np.exp(-((phi + 0.68) / 0.60) ** 4) * (1 + 0.08 * np.sin(phi * 3))
    return r + 0.16 * np.exp(-((phi + 1.08) / 0.07) ** 2)   # маленький «хвостик»


def polar_pt(phi, rr, fore=True):
    R = float(R_fore(phi) if fore else R_hind(phi))
    return R * rr * math.cos(phi), R * rr * math.sin(phi)


EYE = polar_pt(-0.70, 0.58, False)
APEX_SPOTS = [polar_pt(a, 0.72) for a in (0.33, 0.52, 0.71, 0.90)]

ATTACH = (0.0, 0.0)  # уточняется в Scene (точка крепления кокона к ветке)


def branch_y(x):
    return 0.52 + 0.035 * np.sin(1.4 * x + 0.7) - 0.03 * x


def branch_th(x, xs, xe):
    return (0.03 + 0.025 * (xe - x) / (xe - xs)) * ss(xe, xe - 0.35, x)


# ---------------- сценарий (что происходит в момент t) ----------------------
def timeline(t, xmax):
    p = (t % T) / T
    s = {"p": p}
    s["ripe"] = float(ss(0.04, 0.15, p) * (1 - ss(0.25, 0.27, p)))
    s["crack"] = float(ss(0.12, 0.19, p))
    s["split"] = float(ss(0.18, 0.26, p))
    s["wrap"] = float(ss(0.76, 0.89, p))
    s["threads"] = float(ss(0.75, 0.78, p) * (1 - ss(0.88, 0.94, p)))
    s["cvis"] = p < 0.27 or p > 0.75
    s["reverse"] = p > 0.5

    gb = ss(0.18, 0.25, p) * (1 - ss(0.80, 0.88, p))
    gw = ss(0.23, 0.33, p) * (1 - ss(0.78, 0.86, p))
    s["gb"], s["gw"] = float(gb), float(gw)
    s["bvis"] = gb > 0.01
    s["sat"] = float(ss(0.26, 0.36, p) * (1 - 0.6 * ss(0.77, 0.84, p)))

    # взмахи крыльями: theta=0 — раскрыты, 1.45 — сложены
    closed = max(1 - ss(0.31, 0.345, p), ss(0.745, 0.79, p))
    slow = ss(0.33, 0.36, p) * (1 - ss(0.455, 0.475, p)) + ss(0.69, 0.71, p) * (1 - ss(0.74, 0.76, p))
    fast = ss(0.46, 0.485, p) * (1 - ss(0.685, 0.705, p))
    breathe = 0.5 - 0.5 * math.cos(W(30) * t)       # плавные взмахи на ветке
    beat = 0.5 - 0.5 * math.cos(W(160) * t)         # быстрые взмахи в полёте
    theta = 1.42 * closed + 1.2 * slow * breathe ** 1.3 + 1.2 * fast * beat
    s["f"] = max(math.cos(min(theta, 1.45)), 0.07)

    a = 0.05 * math.sin(W(13) * t) + 0.02 * math.sin(W(31) * t)
    a += 0.03 * s["crack"] * (1 - s["split"]) * math.sin(W(240) * t)
    s["sway"] = a

    x, y, e, sp = bpos(t, xmax)
    x2, _, _, _ = bpos(t + 0.05, xmax)
    vx = (x2 - x) / 0.05
    s["bpos"] = (x, y)
    s["flight"] = e
    s["tilt"] = a * (1 - e) - e * 0.45 * math.tanh(vx * 0.5)
    s["scale"] = 0.55 * (1 - 0.16 * e * (0.5 - 0.5 * math.cos(TAU * sp * 2)))
    s["fast"] = fast
    return s


FL0, FL1 = 0.47, 0.70


def bpos(t, xmax):
    """Положение бабочки: висит под веткой или летит по петляющей траектории."""
    p = (t % T) / T
    a = 0.05 * math.sin(W(13) * t) + 0.02 * math.sin(W(31) * t)
    ax, ay = ATTACH
    hang = 0.50
    hx, hy = ax + math.sin(a) * hang, ay - math.cos(a) * hang
    sp = min(max((p - FL0) / (FL1 - FL0), 0.0), 1.0)
    e = math.sin(math.pi * sp) ** 2
    xr = min(0.70 * xmax, 1.35)
    ox = xr * math.sin(TAU * sp) + 0.25 * xr * math.sin(2 * TAU * sp)
    oy = -0.62 * math.sin(math.pi * sp) + 0.18 * math.sin(3 * TAU * sp)
    bob = 0.022 * math.sin(W(160) * t + 1.0) * math.sqrt(e)
    return hx + e * ox, hy + e * oy + bob, e, sp


# ---------------- сцена ----------------------------------------------------
class Scene:
    def __init__(self, cols, rows):
        global ATTACH
        self.cols, self.rows = cols, rows
        c = np.arange(cols)
        r = np.arange(rows)
        self.X = np.repeat(((c - cols / 2 + 0.5) / rows)[None, :], rows, 0)
        self.Y = np.repeat(((rows / 2 - r - 0.5) * 2 / rows)[:, None], cols, 1)
        self.px = 2.0 / rows
        self.xmax = cols / (2 * rows)
        self.bxs, self.bxe = -self.xmax - 0.1, 0.95
        ATTACH = (0.0, float(branch_y(0.0) - branch_th(0.0, self.bxs, self.bxe) * 0.6))

        rng = np.random.default_rng(7)
        self.noise = rng.random((rows, cols))
        self.leaves = [(-1.05, 1.1, 0.22, 2), (-0.55, -1.8, 0.24, 3), (0.58, -1.3, 0.20, 6)]

    # --- утилиты ---
    def region(self, x0, x1, y0, y1):
        rows, cols = self.rows, self.cols
        c0 = max(int(math.floor(x0 * rows + cols / 2 - 0.5)), 0)
        c1 = min(int(math.ceil(x1 * rows + cols / 2 - 0.5)) + 1, cols)
        r0 = max(int(math.floor(rows / 2 - 0.5 - y1 * rows / 2)), 0)
        r1 = min(int(math.ceil(rows / 2 - 0.5 - y0 * rows / 2)) + 1, rows)
        if c0 >= c1 or r0 >= r1:
            return None
        return slice(r0, r1), slice(c0, c1)

    def blend(self, reg, rgb, a):
        rs, cs = reg
        sub = self.fg[rs, cs]
        sub += (np.asarray(rgb, float) - sub) * a[..., None]
        self.over[rs, cs][a > 0.5] = -1

    def glow(self, x, y, sig, rgb, inten):
        if inten < 0.01:
            return
        sig = max(sig, 0.6 * self.px)
        e = 3 * sig
        reg = self.region(x - e, x + e, y - e, y + e)
        if reg is None:
            return
        rs, cs = reg
        d2 = (self.X[rs, cs] - x) ** 2 + (self.Y[rs, cs] - y) ** 2
        self.fg[rs, cs] += np.asarray(rgb) * (inten * np.exp(-d2 / (sig * sig)))[..., None]

    # --- слои ---
    def background(self, t):
        return np.zeros((self.rows, self.cols, 3))

    def branch(self, t):
        reg = self.region(self.bxs, self.bxe, 0.3, 0.8)
        if reg is None:
            return
        rs, cs = reg
        X, Y = self.X[rs, cs], self.Y[rs, cs]
        yb = branch_y(X)
        th = branch_th(X, self.bxs, self.bxe)
        d = np.abs(Y - yb) - th
        # веточка вверх-вправо
        dt, h = seg_dist(X, Y, 0.40, float(branch_y(0.40)), 0.78, 0.74)
        d = np.minimum(d, dt - 0.016 * (1 - 0.6 * h))
        cov = fill(d, self.px)
        ny = np.clip((Y - yb) / np.maximum(th, 1e-3), -1, 1)
        lam = 0.35 + 0.65 * (0.5 + 0.5 * ny)
        bark = 0.72 + 0.28 * np.sin(X * 55 + 4 * np.sin(X * 7) + ny * 2.0)
        knot = 1 - 0.5 * (1 - ss(0.0, 0.03, np.hypot(X + 0.9, Y - branch_y(-0.9))))
        col = np.array([0.62, 0.42, 0.26]) * (lam * bark * knot)[..., None]
        self.blend(reg, col, cov)

    def leaf_layer(self, t):
        for bx, ang, ln, k in self.leaves:
            if bx < self.bxs:
                continue
            by = float(branch_y(bx))
            a = ang + 0.09 * math.sin(W(7 + k) * t + k)
            ca, sa = math.cos(a), math.sin(a)
            reg = self.region(bx - ln - 0.05, bx + ln + 0.05, by - ln - 0.05, by + ln + 0.05)
            if reg is None:
                continue
            rs, cs = reg
            dx, dy = self.X[rs, cs] - bx, self.Y[rs, cs] - by
            du = dx * ca + dy * sa
            dv = -dx * sa + dy * ca
            al = du / ln
            alc = np.clip(al, 0, 1)
            hw = 0.30 * ln * np.sin(math.pi * alc) ** 0.9 * (1 - 0.25 * alc)
            d = np.maximum(np.abs(dv) - hw, np.maximum(-al, al - 1) * ln)
            cov = fill(d, self.px)
            rel = np.abs(dv) / np.maximum(hw, 1e-3)
            col = M((0.10, 0.35, 0.12), (0.35, 0.75, 0.30), 0.3 + 0.7 * (1 - rel) * (0.6 + 0.4 * alc))
            rib = 1 - ss(0.004, 0.012, np.abs(dv))
            side = ss(0.7, 0.95, np.cos((alc * 9 - rel * 2.5) * TAU / 2))
            col = M(col, (0.6, 0.9, 0.45), np.clip(rib * 0.8 + side * 0.25, 0, 1))
            self.blend(reg, col, cov)



    def silk(self, st, t):
        """Шёлковая нить, на которой висит бабочка."""
        hangw = max(0.0, 1 - st["flight"] * 25) * st["gb"]
        if hangw < 0.02 or st["split"] < 0.5 and not st["reverse"]:
            return
        ax, ay = ATTACH
        x, y = st["bpos"]
        a = st["tilt"]
        hx = x - math.sin(a) * 0.25 * st["scale"]
        hy = y + math.cos(a) * 0.25 * st["scale"]
        reg = self.region(min(ax, hx) - 0.03, max(ax, hx) + 0.03, hy - 0.02, ay + 0.02)
        if reg is None:
            return
        rs, cs = reg
        d, _ = seg_dist(self.X[rs, cs], self.Y[rs, cs], ax, ay, hx, hy)
        self.blend(reg, (0.85, 0.85, 0.8), fill(d - 0.004, self.px) * 0.7 * hangw)

    def butterfly(self, st, t):
        S = st["scale"]
        x0, y0 = st["bpos"]
        tilt = st["tilt"]
        gw = max(st["gw"], 0.04)
        gb = max(st["gb"], 0.05)
        f = st["f"]
        ext = S * 1.1
        reg = self.region(x0 - ext, x0 + ext, y0 - ext, y0 + ext)
        if reg is None:
            return
        rs, cs = reg
        X, Y = self.X[rs, cs] - x0, self.Y[rs, cs] - y0
        c, s_ = math.cos(tilt), math.sin(tilt)
        lx = (c * X + s_ * Y) / S
        ly = (-s_ * X + c * Y) / S
        pxl = self.px / S

        # ---------- крылья ----------
        if st["gw"] > 0.02:
            wu = np.abs(lx) / (f * gw)
            wv = (ly - 0.02) / gw
            r = np.hypot(wu, wv)
            phi = np.arctan2(wv, wu)
            Rf, Rh = R_fore(phi), R_hind(phi)
            fore = Rf >= Rh
            R = np.maximum(Rf, Rh) * (1 + 0.025 * np.cos(phi * 26))
            cr = 1 - st["gw"]
            R = R * (1 + 0.22 * cr * np.sin(phi * 11 + r * 23))          # мятые мокрые крылья
            cov = fill(r - R, pxl / gw * 1.3)
            rr = r / np.maximum(R, 1e-3)

            q = np.clip(rr * 1.05 + 0.18 * (1 - f) + 0.06 * math.sin(W(20) * t) * np.sin(phi * 2), 0, 1)
            c_fore = np.where(q[..., None] < 0.5,
                              M((0.10, 0.06, 0.35), (0.10, 0.60, 1.00), q * 2),
                              M((0.10, 0.60, 1.00), (0.90, 0.25, 0.95), q * 2 - 1))
            c_hind = np.where(q[..., None] < 0.5,
                              M((0.06, 0.12, 0.30), (0.10, 0.85, 0.85), q * 2),
                              M((0.10, 0.85, 0.85), (1.00, 0.50, 0.15), q * 2 - 1))
            col = np.where(fore[..., None], c_fore, c_hind)

            # жилки
            D = 0.24
            vd = r * np.abs(((phi + 0.05) / D + 0.5) % 1 - 0.5) * D
            vein = (1 - ss(0.010, 0.028, vd)) * ss(0.12, 0.3, rr) * (1 - ss(0.80, 0.86, rr))
            cell = (1 - ss(0.012, 0.03, np.abs(rr - 0.45) * R)) * fore * (phi > 0.15) * (phi < 1.05)
            col = col * (1 - 0.7 * np.clip(vein + cell, 0, 1))[..., None]
            # пятна у вершины переднего крыла
            for sx, sy in APEX_SPOTS:
                sp = 1 - ss(0.035, 0.06, np.hypot(wu - sx, wv - sy))
                col = M(col, (1.0, 0.95, 0.7), sp)
            # «глазок» на заднем крыле
            pul = 1 + 0.06 * math.sin(W(20) * t)
            de = np.hypot(wu - EYE[0], wv - EYE[1]) / (0.12 * pul)
            col = M(col, (0.05, 0.02, 0.03), 1 - ss(0.92, 1.0, de))
            col = M(col, (1.0, 0.78, 0.12), 1 - ss(0.76, 0.84, de))
            col = M(col, (0.95, 0.30, 0.05), 1 - ss(0.55, 0.62, de))
            col = M(col, (0.02, 0.02, 0.06), 1 - ss(0.38, 0.45, de))
            col = M(col, (0.75, 0.92, 1.0), 1 - ss(0.14, 0.2, np.hypot(wu - EYE[0] + 0.02, wv - EYE[1] - 0.02) / (0.12 * pul)))
            # тёмная кайма с белыми точками
            band = ss(0.80, 0.86, rr)
            col = M(col, (0.03, 0.02, 0.06), band * 0.92)
            for rrow, nd in ((0.925, 26), (0.85, 13)):
                da = (((phi * nd / math.pi) % 1) - 0.5) * math.pi / nd * r
                dot = 1 - ss(0.014, 0.03, np.hypot(da, (rr - rrow) * R))
                col = M(col, (1.0, 0.97, 0.9), dot * band)
            # тёмный пушистый корень крыла
            col = col * (0.3 + 0.7 * ss(0.0, 0.28, rr))[..., None]
            # освещение и переливы при взмахе
            shade = 0.45 + 0.55 * f
            shim = 0.35 * f * np.exp(-((rr - 0.55 - 0.25 * math.sin(W(20) * t)) / 0.12) ** 2) * (0.5 + 0.5 * np.cos(phi * 3))
            col = col * shade + np.array([0.7, 0.85, 1.0]) * shim[..., None]
            # бледные влажные крылья сразу после появления
            gray = col.mean(axis=2)
            pale = np.stack([gray * 0.5 + 0.30, gray * 0.5 + 0.28, gray * 0.5 + 0.25], -1)
            col = M(pale, col, st["sat"])
            self.blend(reg, col, cov * 0.97)

        # ---------- тело ----------
        bx, by = lx / gb, ly / gb
        aab = pxl / gb * 1.2
        d_t = ellipse_sdf(bx, by - 0.04, 0.065, 0.14)
        d_a = ellipse_sdf(bx, by + 0.25, 0.048, 0.25)
        d_h = np.hypot(bx, by - 0.22) - 0.058
        d = np.minimum(np.minimum(d_t, d_a), d_h)
        cov = fill(d, aab)
        sh = np.clip(1 - (bx / 0.065) ** 2, 0, 1) ** 0.5
        seg = 0.5 + 0.5 * np.cos((by + 0.25) * 55)
        col = M((0.25, 0.2, 0.16), (0.70, 0.58, 0.45), sh * (0.6 + 0.4 * np.where(d_a < d_t, seg, self.noise[rs, cs])))
        eye = 1 - ss(0.018, 0.028, np.hypot(np.abs(bx) - 0.04, by - 0.235))
        col = M(col, (0.08, 0.04, 0.04), eye)
        self.blend(reg, col, cov)
        # усики
        dmin = np.full(bx.shape, 9.0)
        for side in (-1, 1):
            prev = None
            for i in range(15):
                u = i / 14
                wig = 0.02 * math.sin(W(30) * t + u * 3 + side) * u
                pxp = side * (0.02 + 0.22 * u + 0.05 * u * u) + wig
                pyp = 0.26 + 0.40 * u - 0.08 * u * u
                if prev:
                    dd, _ = seg_dist(bx, by, prev[0], prev[1], pxp, pyp)
                    dmin = np.minimum(dmin, dd - 0.008)
                prev = (pxp, pyp)
            dmin = np.minimum(dmin, np.hypot(bx - prev[0], by - prev[1]) - 0.03)
        self.blend(reg, (0.85, 0.75, 0.6), fill(dmin, aab * 0.8))

    def cocoon(self, st, t):
        ax, ay = ATTACH
        a = st["sway"]
        L = 0.62
        reg = self.region(ax - 0.45, ax + 0.45, ay - L - 0.15, ay + 0.05)
        if reg is None:
            return
        rs, cs = reg
        X, Y = self.X[rs, cs] - ax, self.Y[rs, cs] - ay
        ca, sa = math.cos(a), math.sin(a)
        u = ca * X + sa * Y
        v = -sa * X + ca * Y
        tt = -v / L
        tc = np.clip(tt, 0, 1)
        width = 0.36 * tc ** 0.55 * (1 - tc) ** 0.85 + 0.014 * (1 - ss(0.0, 0.12, tc))
        uu = u - 0.025 * np.sin(math.pi * tc)
        d = np.maximum(np.abs(uu) - width, np.maximum(-tt, tt - 1) * L)
        cov = fill(d, self.px * 1.1)
        nx = np.clip(uu / np.maximum(width, 1e-4), -1, 1)
        nz = np.sqrt(1 - nx * nx)
        lam = np.clip(0.3 + 0.7 * (0.75 * nz - 0.45 * nx + 0.1), 0, 1.1)
        col = M((0.06, 0.30, 0.18), (0.32, 0.82, 0.50), lam)
        col *= ((0.86 + 0.14 * np.cos(tc * 70 + nx * 2)) * (0.92 + 0.08 * np.cos(nx * 9)))[..., None]
        # золотые точки и тёмная полоска — как у настоящей куколки
        line = 1 - ss(0.003, 0.009, np.abs(tc - 0.285) * L)
        col = M(col, (0.03, 0.05, 0.03), line * 0.9)
        band = 1 - ss(0.006, 0.016, np.abs(tc - 0.31) * L)
        col = M(col, (1.0, 0.82, 0.25), band * ss(0.4, 0.9, np.cos(nx * 11)))
        spots = 1 - ss(0.008, 0.02, np.hypot((np.abs(nx) - 0.45) * width, (tc - 0.80) * L))
        col = M(col, (1.0, 0.85, 0.3), spots)
        spec = np.exp(-((nx + 0.45) / 0.18) ** 2) * np.exp(-((tc - 0.45) / 0.25) ** 2) * 0.45
        col = col + spec[..., None]

        if not st["reverse"]:
            # созревание: оболочка темнеет, сквозь неё видны крылья
            rp = st["ripe"]
            pat = (0.5 + 0.5 * np.sin(nx * 7 + tc * 18)) * ss(0.2, 0.35, tc)
            ripe_col = M((0.06, 0.04, 0.08), (0.9, 0.35, 0.9), pat * 0.55)
            col = M(col, ripe_col * lam[..., None] + spec[..., None] * 0.6, rp)
            col *= 0.93 + 0.07 * math.sin(W(25) * t)
            # трещины от низа вверх
            ck = st["crack"]
            if ck > 0:
                front = 1 - ck * 1.15
                cl = np.abs(np.sin(uu * 45 + 5 * np.sin(tt * 11) + tt * 3))
                crack = (1 - ss(0.04, 0.13, cl)) * ss(front, front + 0.06, tc) * ck
                seam = (1 - ss(0.004, 0.016, np.abs(uu))) * ss(front - 0.1, front, tc) * ck
                g = np.clip(np.maximum(crack * 0.85, seam), 0, 1)
                col = M(col, (1.0, 0.88, 0.6), g)
            sp = st["split"]
            if sp > 0:
                gap = sp * 0.12
                cov = cov * ss(gap * 0.4, gap + 1e-4, np.abs(uu)) * (1 - sp) ** 1.4
            self.blend(reg, col, cov)
            if ck > 0:
                self.glow(ax, ay - L * 0.6, 0.10, (1.0, 0.75, 0.4), 0.12 * ck * (1 - sp))
        else:
            # обратный путь: шёлк оплетает бабочку сверху вниз
            p = st["p"]
            w = st["wrap"] * 1.05
            m = 1 - ss(w - 0.06, w, tc)
            col = M((0.85, 0.88, 0.80), col, ss(0.82, 0.93, p))
            self.blend(reg, col, cov * m)
            th1 = np.cos(TAU * (tc * 9 + nx * 0.9) - W(60) * t)
            th2 = np.cos(TAU * (tc * 9 - nx * 0.9) + W(60) * t)
            thr = np.maximum(ss(0.86, 0.98, th1), ss(0.86, 0.98, th2))
            front = ss(w + 0.2, w, tc) * (1 - m)
            ta = st["threads"] * thr * (m * 0.5 + front) * (1 - ss(-0.004, 0.012, d))
            self.blend(reg, (0.95, 0.95, 0.9), np.clip(ta, 0, 1))
            if st["threads"] > 0:
                self.glow(ax, ay - L * w * 0.9, 0.06, (0.9, 0.9, 1.0), 0.25 * st["threads"])

    def trail(self, st, t):
        e0 = st["flight"]
        if e0 < 0.02:
            return
        for k in range(1, 32):
            tk = t - k * 0.045
            x, y, e, _ = bpos(tk, self.xmax)
            if e < 0.02:
                continue
            fade = (1 - k / 32) ** 2
            tw = 0.55 + 0.45 * math.sin(k * 2.7 + W(200) * t)
            jx = 0.02 * math.sin(k * 12.9 + W(7) * t)
            jy = 0.02 * math.cos(k * 7.3 + W(9) * t) - 0.004 * k
            self.glow(x + jx, y + jy, 0.012 + 0.0012 * k, (1.0, 0.85, 0.5), 0.9 * e * fade * tw)

    # --- кадр ---
    def render(self, t):
        st = timeline(t, self.xmax)
        bg = self.background(t)
        self.fg = np.zeros((self.rows, self.cols, 3))
        self.over = np.full((self.rows, self.cols), -1, dtype=int)
        self.branch(t)
        self.leaf_layer(t)
        self.silk(st, t)
        if st["bvis"]:
            self.butterfly(st, t)
        if st["cvis"]:
            self.cocoon(st, t)
        self.trail(st, t)

        fg = np.clip(self.fg, 0, None)
        mx = fg.max(axis=2)
        lum = 0.3 * fg[..., 0] + 0.59 * fg[..., 1] + 0.11 * fg[..., 2]
        v = np.clip(0.55 * mx + 0.45 * lum, 0, 1) ** 0.85
        idx = (v * (len(RAMP) - 1)).astype(int)
        idx[v < 0.03] = 0
        disp = fg / np.maximum(mx, 1e-4)[..., None] * np.clip(0.35 + 0.75 * mx, 0, 1)[..., None]
        disp = np.clip(disp, 0, 1)
        ov = self.over >= 0
        idx[ov] = self.over[ov]
        return idx, disp, bg


# ---------------- вывод в терминал ------------------------------------------
def to_ansi(idx, disp, bg, use_bg):
    rows, cols = idx.shape
    F = ((disp * 255).astype(np.uint8) & 0xFC).tolist()
    B = ((bg * 255).astype(np.uint8) & 0xFC).tolist()
    C = CHARS[idx].tolist()
    out = []
    for r in range(rows):
        parts = ["\x1b[%d;1H" % (r + 1)]
        pf = pb = None
        fr, br, cr = F[r], B[r], C[r]
        for c in range(cols):
            ch = cr[c]
            if use_bg:
                b = br[c]
                if b != pb:
                    parts.append("\x1b[48;2;%d;%d;%dm" % (b[0], b[1], b[2]))
                    pb = b
            if ch != " ":
                f = fr[c]
                if f != pf:
                    parts.append("\x1b[38;2;%d;%d;%dm" % (f[0], f[1], f[2]))
                    pf = f
            parts.append(ch)
        out.append("".join(parts))
    return "".join(out)


def run_terminal(args):
    if os.name == "nt":
        os.system("")  # включает ANSI-последовательности в консоли Windows
    w = sys.stdout.write
    w("\x1b[?1049h\x1b[?25l\x1b[2J")
    scene = None
    start = time.perf_counter()
    try:
        while True:
            t0 = time.perf_counter()
            cols, rows = shutil.get_terminal_size((120, 40))
            if scene is None or (cols, rows) != (scene.cols, scene.rows):
                scene = Scene(cols, rows)
                w("\x1b[0m\x1b[2J")
            t = (t0 - start) * args.speed + args.start
            idx, disp, bg = scene.render(t)
            w(to_ansi(idx, disp, bg, not args.no_bg))
            sys.stdout.flush()
            dt = 1.0 / args.fps - (time.perf_counter() - t0)
            if dt > 0:
                time.sleep(dt)
    except KeyboardInterrupt:
        pass
    finally:
        w("\x1b[0m\x1b[?25h\x1b[?1049l")
        sys.stdout.flush()


# ---------------- экспорт в видео / gif -------------------------------------
def load_font(size):
    from PIL import ImageFont
    for name in ("DejaVuSansMono.ttf", "consola.ttf", "Consolas.ttf", "cour.ttf", "Menlo.ttc",
                 "LiberationMono-Regular.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
                 "/System/Library/Fonts/Menlo.ttc", "C:/Windows/Fonts/consola.ttf"):
        try:
            return ImageFont.truetype(name, size), True
        except OSError:
            pass
    try:
        return ImageFont.load_default(size=size), True
    except TypeError:
        return ImageFont.load_default(), False


def glyph_masks(cw, ch):
    from PIL import Image, ImageDraw
    font, tt = load_font(max(6, int(round(cw / 0.6 * 0.98))))
    masks = np.zeros((len(RAMP), ch, cw), np.float32)
    for i, c in enumerate(RAMP):
        im = Image.new("L", (cw, ch), 0)
        dr = ImageDraw.Draw(im)
        if tt:
            dr.text((cw / 2, ch / 2), c, fill=255, font=font, anchor="mm")
        else:
            dr.text((0, 0), c, fill=255, font=font)
        masks[i] = np.asarray(im, np.float32) / 255.0
    return masks


def export(args):
    Wpx, Hpx = (int(v) for v in args.size.lower().split("x"))
    cw = max(4, Wpx // args.cols)
    ch = cw * 2
    cols, rows = Wpx // cw, Hpx // ch
    masks = glyph_masks(cw, ch)
    scene = Scene(cols, rows)
    n = int(round(args.seconds * args.fps))
    path = args.export
    gif = path.lower().endswith(".gif")
    frames, writer = [], None
    if not gif:
        import imageio.v2 as iio
        writer = iio.get_writer(path, fps=args.fps, codec="libx264", quality=8,
                                macro_block_size=1, pixelformat="yuv420p")
    pad_y, pad_x = Hpx - rows * ch, Wpx - cols * cw
    print(f"Экспорт {n} кадров, сетка {cols}x{rows} символов, {Wpx}x{Hpx} px -> {path}")
    for i in range(n):
        t = args.start + i / args.fps
        idx, disp, bg = scene.render(t)
        m = masks[idx][..., None]                              # rows, cols, ch, cw, 1
        img = bg[:, :, None, None, :] + m * (disp - bg)[:, :, None, None, :]
        img = img.transpose(0, 2, 1, 3, 4).reshape(rows * ch, cols * cw, 3)
        img = np.pad(img, ((pad_y // 2, pad_y - pad_y // 2), (pad_x // 2, pad_x - pad_x // 2), (0, 0)), mode="edge")
        frame = (np.clip(img, 0, 1) * 255).astype(np.uint8)
        if gif:
            from PIL import Image
            frames.append(Image.fromarray(frame).convert("P", palette=Image.ADAPTIVE, colors=255))
        else:
            writer.append_data(frame)
        if i % 30 == 0:
            print(f"  {i}/{n}", end="\r", flush=True)
    if gif:
        frames[0].save(path, save_all=True, append_images=frames[1:], loop=0,
                       duration=int(1000 / args.fps), optimize=False)
    else:
        writer.close()
    print(f"\nГотово: {path}")


def main():
    ap = argparse.ArgumentParser(description="ASCII-анимация жизненного цикла бабочки")
    ap.add_argument("--fps", type=float, default=60, help="кадров в секунду (по умолчанию 60)")
    ap.add_argument("--speed", type=float, default=1.0, help="скорость анимации (1 = цикл 40 с)")
    ap.add_argument("--start", type=float, default=0.0, help="с какой секунды цикла начать")
    ap.add_argument("--no-bg", action="store_true", help="не закрашивать фон терминала")
    ap.add_argument("--export", metavar="FILE", help="сохранить цикл в .mp4 или .gif вместо показа")
    ap.add_argument("--size", default="2520x1680", help="размер видео при экспорте")
    ap.add_argument("--cols", type=int, default=252, help="ширина в символах при экспорте (252 -> символ 10x20 px)")
    ap.add_argument("--seconds", type=float, default=T, help="длительность экспорта (по умолчанию ровно 1 цикл)")
    args = ap.parse_args()
    if args.export:
        export(args)
    else:
        run_terminal(args)


if __name__ == "__main__":
    main()
