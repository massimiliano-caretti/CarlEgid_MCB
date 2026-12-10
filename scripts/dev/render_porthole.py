"""
The porthole frame of the work area (the owner, 2026-12-10): the window of the space station's cupola drawn as a
frame on the left and top edges of the chat, its top-left corner rounded, the user's wallpaper seen through it.
Drawn here, not cut from a photo: crisp layers with computed light (from the top left), outer to inner:
dark panel with bolts, blue-grey ring, toothed ring, light thread, red satin ring, dark gap, brushed silver ring,
dark seal sloping to the glass. Writes interface/assets/porthole/top.png, left.png and corner.png at twice the CSS
size (sharp on dense screens); the sizes below are the CSS ones and must match css/shell.css (--porthole-*).
    python scripts/dev/render_porthole.py
"""
import math, json, sys
from pathlib import Path
import numpy as np
from PIL import Image
OUT = Path(__file__).resolve().parents[2] / "interface" / "assets" / "porthole"
B = 40          # band, css px
RI = 64         # inner radius of the corner, css px
TILE = 256      # repeat length, css px
P = 6.4         # tooth period (TILE / 40)
BOLT = 128      # bolt spacing
DPR, SS = 2, 3  # output density, supersampling
K = DPR * SS    # samples per css px
rng = np.random.default_rng(7)

# layers outer -> inner: (start, end, colour, kind)
LAYERS = [
    (0.0, 10.0, (44, 46, 52), "panel"),
    (10.0, 12.2, (112, 126, 146), "bead"),
    (12.2, 19.6, (27, 29, 35), "teeth"),
    (19.6, 20.8, (214, 208, 198), "bead"),
    (20.8, 25.4, (128, 38, 33), "bead"),
    (25.4, 26.3, (30, 24, 24), "flat"),
    (26.3, 31.6, (158, 164, 172), "bead"),
    (31.6, 40.0, (58, 42, 37), "lip"),
]
def height(t):
    h = np.zeros_like(t)
    for a, b, _, kind in LAYERS:
        m = (t >= a) & (t < b); u = (t[m] - a) / (b - a) * 2 - 1
        if kind == "bead": h[m] = 0.55 * np.sqrt(np.clip(1 - u * u, 0, 1))
        elif kind == "panel": h[m] = 0.15
        elif kind == "teeth": h[m] = 0.05
        elif kind == "flat": h[m] = -0.05
        elif kind == "lip": h[m] = -0.05 - 0.9 * ((u + 1) / 2) ** 1.6
    return h
def base(t):
    c = np.zeros(t.shape + (3,))
    for a, b, col, kind in LAYERS:
        m = (t >= a) & (t < b); c[m] = col
    return c, t
# brushed-metal grain: along s, periodic over TILE
NS = TILE * K
grain_rows = 64
g = rng.normal(0, 1, (grain_rows, NS))
for _ in range(3):                                     # streaks: smooth along s
    g = (g + np.roll(g, 1, 1) + np.roll(g, -1, 1) + np.roll(g, 2, 1) + np.roll(g, -2, 1)) / 5
g /= g.std()
def grain(t, s):
    i = np.clip((t / B * (grain_rows - 1)).astype(int), 0, grain_rows - 1)
    j = (np.mod(s, TILE) * K).astype(int) % NS
    return g[i, j]

def shade(t, s):
    """t: distance from the outer edge (css px), s: length along the frame (css px) -> RGB 0..255"""
    col, _ = base(t)
    h = height(t)
    # normal from the height profile (finite difference along t), light from the outer side, above
    dt = 0.05
    dh = (height(t + dt) - height(t - dt)) / (2 * dt)
    n = np.stack([-dh * 3.0, np.ones_like(t)], -1); n /= np.linalg.norm(n, axis=-1, keepdims=True)
    L = np.array([-0.55, 1.0]); L /= np.linalg.norm(L)
    H = L + np.array([0, 1.0]); H /= np.linalg.norm(H)
    diff = np.clip(n @ L, 0, 1); spec = np.clip(n @ H, 0, 1) ** 36
    metal = np.isin(np.digitize(t, [l[0] for l in LAYERS]) - 1, [1, 3, 4, 6])
    light = 0.38 + 0.75 * diff
    rgb = col * light[..., None] + (spec * np.where(metal, 120, 35))[..., None]
    # teeth: light rounded blocks on the dark band
    a, b = 12.2, 19.6
    inband = (t >= a + 0.9) & (t < b - 0.9)
    ph = np.mod(s, P) / P
    tooth = inband & (ph > 0.18) & (ph < 0.68)
    # rounded ends of each tooth along t
    tt = (t - (a + b) / 2) / ((b - a) / 2 - 0.9)
    tooth &= np.abs(tt) < 1
    tshade = 0.75 + 0.35 * np.clip(-tt, -1, 1)            # lit on the outer half
    tcol = np.array([200, 203, 209])
    rgb = np.where(tooth[..., None], tcol * tshade[..., None], rgb)
    # bolts on the panel
    bs = np.mod(s - BOLT / 2, BOLT); bs = np.where(bs > BOLT / 2, bs - BOLT, bs)
    r = np.hypot(bs, t - 5.0)
    head = r < 2.9
    hx, hy = bs + 0.9, t - 5.0 + 0.9                       # highlight towards the light
    hl = np.clip(1 - np.hypot(hx, hy) / 2.6, 0, 1)
    bolt = np.array([128, 133, 140]) * (0.55 + 0.6 * hl[..., None]) + (hl ** 3 * 90)[..., None]
    ring = (r >= 2.9) & (r < 3.6)
    rgb = np.where(head[..., None], bolt, rgb)
    rgb = np.where(ring[..., None], rgb * 0.45, rgb)       # its seat, in shadow
    # grain on metal, faint on the rest
    gr = grain(t, s)
    rgb = rgb * (1 + gr[..., None] * np.where(metal, 0.06, 0.025)[..., None])
    return np.clip(rgb, 0, 255)

def down(arr):
    h, w = arr.shape[:2]
    return arr.reshape(h // SS, SS, w // SS, SS, -1).mean(axis=(1, 3))

ARC = math.pi / 2 * (RI + B / 2)
# top strip: rows t (outer at the top), columns s = ARC + x
y = (np.arange(B * K) + 0.5) / K; x = (np.arange(TILE * K) + 0.5) / K
T, X = np.meshgrid(y, x, indexing="ij")
top = down(shade(T, ARC + X))
Image.fromarray(top.astype(np.uint8)).save(OUT / "top.png", optimize=True)
# left strip: columns t (outer at the left), rows going down: s = -y
Y, Tl = np.meshgrid(x, y, indexing="ij")
left = down(shade(Tl, -Y))
Image.fromarray(left.astype(np.uint8)).save(OUT / "left.png", optimize=True)
# corner: exact quarter circle
Sz = RI + B
c = (np.arange(Sz * K) + 0.5) / K
Xc, Yc = np.meshgrid(c, c)
d = np.hypot(Sz - Xc, Sz - Yc)
phi = np.arctan2(Sz - Yc, Sz - Xc)                         # 0 at the left, pi/2 at the top
t = Sz - d
s = phi * (RI + B / 2)
rgb = shade(np.clip(t, 0, B - 1e-3), s)
alpha = ((t >= 0) & (t < B)).astype(float) * 255
corner = down(np.concatenate([rgb, alpha[..., None]], -1))
Image.fromarray(corner.astype(np.uint8), "RGBA").save(OUT / "corner.png", optimize=True)
print(json.dumps({"band": B, "tile": TILE, "corner": Sz, "ri": RI, "dpr": DPR}))
