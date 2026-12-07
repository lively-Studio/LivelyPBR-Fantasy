#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Minecraft Java 26.3 - "outline enhanced" labPBR 1.3 block texture pack generator.

Input : vanilla client jar (26.3.jar)
Output: Full pack (outlined albedo + labPBR channels)

Design notes
- Border: 1px perimeter per frame, hue kept from block's average color, darker + slightly
  more saturated, so every block is identifiable in-world.
- labPBR 1.3: _n (nx, ny[DirectX green-down], material AO, POM height)
              _s (perceptual smoothness, F0/metal ID, porosity|SSS, emission)
              _e (OptiFine standalone emissive, alpha opaque)
- Animated strips: parse .png.mcmeta for frame height; copy mcmeta to every channel.
- Biome tint is baked into albedo (grass/leaves/water).
- All randomness is keyed by zlib.crc32(name) for reproducibility.
"""

import io
import json
import math
import os
import re
import sys
import zipfile
import zlib
from collections import Counter

import numpy as np
from PIL import Image, ImageDraw, ImageFont

JAR = "/Users/cangcang/Library/Application Support/minecraft/versions/26.3/26.3.jar"
ROOT = os.path.dirname(os.path.abspath(__file__))
BUILD = os.path.join(ROOT, "build")
OUT = os.path.join(ROOT, "output")
PREFIX = "assets/minecraft/textures/block/"
TEXPROPS = "assets/minecraft/textures/texture.properties"

# --------------------------------------------------------------------------- utils

def seed_of(name):
    return zlib.crc32(name.encode("utf-8")) & 0xFFFFFFFF


def box_blur(a, r=2):
    """Cyclic box blur, works on any trailing dimensions."""
    k = 2 * r + 1
    out = np.zeros_like(a, dtype=np.float32)
    for dy in range(-r, r + 1):
        for dx in range(-r, r + 1):
            out += np.roll(np.roll(a, dy, axis=0), dx, axis=1)
    return out / (k * k)


def smoothstep(edge0, edge1, x):
    t = np.clip((x - edge0) / (edge1 - edge0 + 1e-9), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def value_noise(h, w, gy, gx, rng):
    """Tileable value noise via modulo grid indices + bilinear interpolation."""
    grid = rng.random((gy, gx)).astype(np.float32)
    ys = np.linspace(0, gy, h, endpoint=False)
    xs = np.linspace(0, gx, w, endpoint=False)
    y0 = np.floor(ys).astype(int)
    x0 = np.floor(xs).astype(int)
    y1 = (y0 + 1) % gy
    x1 = (x0 + 1) % gx
    fy = ys - y0
    fx = xs - x0
    a = grid[y0][:, x0]
    b = grid[y0][:, x1]
    c = grid[y1][:, x0]
    d = grid[y1][:, x1]
    return (a * (1 - fx) + b * fx) * (1 - fy)[:, None] + (c * (1 - fx) + d * fx) * fy[:, None]


def fbm(h, w, seed):
    rng = np.random.default_rng(seed)
    a = value_noise(h, w, 4, 4, rng)
    b = value_noise(h, w, 8, 8, rng) if h >= 8 and w >= 8 else a
    c = value_noise(h, w, 16, 16, rng) if h >= 16 and w >= 16 else b
    return 0.55 * a + 0.30 * b + 0.15 * c


def rgb_to_hsv(rgb):
    r, g, b = [x / 255.0 for x in rgb]
    mx, mn = max(r, g, b), min(r, g, b)
    d = mx - mn
    if d < 1e-8:
        h = 0.0
    elif mx == r:
        h = ((g - b) / d) % 6
    elif mx == g:
        h = (b - r) / d + 2
    else:
        h = (r - g) / d + 4
    h /= 6.0
    s = 0.0 if mx < 1e-8 else d / mx
    return h, s, mx


def hsv_to_rgb(h, s, v):
    i = int(h * 6) % 6
    f = h * 6 - int(h * 6)
    p = v * (1 - s)
    q = v * (1 - f * s)
    t = v * (1 - (1 - f) * s)
    table = [(v, t, p), (q, v, p), (p, v, t), (p, q, v), (t, p, v), (v, p, q)]
    return tuple(int(round(x * 255)) for x in table[i])


# --------------------------------------------------------------------------- tint

TINT_EXACT = {
    "grass_block_top": (0x91, 0xBD, 0x59),
    "water_still": (0x3F, 0x76, 0xE4),
    "water_flow": (0x3F, 0x76, 0xE4),
    "lily_pad": (0x20, 0x80, 0x30),
    "spruce_leaves": (0x61, 0x99, 0x61),
    "birch_leaves": (0x80, 0xA7, 0x55),
}
TINT_FOLIAGE = (0x77, 0xAB, 0x2F)
TINT_GRASS = (0x91, 0xBD, 0x59)
TINT_KW = re.compile(r"leaves|grass|fern|vine|lily|plant|bush|shrub|water_still|water_flow", re.I)


def apply_biome_tint(arr, base_name):
    """Bake vanilla biome tint into grayscale textures."""
    opaque = arr[..., 3] > 32
    if not opaque.any():
        return arr
    rgb = arr[..., :3].astype(np.float32)
    samples = rgb[opaque]
    spread = samples.max(axis=1) - samples.min(axis=1)
    near_gray = float(np.median(spread)) < 12.0
    if not (TINT_KW.search(base_name) or base_name in TINT_EXACT) or not near_gray:
        return arr
    tint = TINT_EXACT.get(base_name)
    if tint is None:
        tint = TINT_FOLIAGE if "leaf" in base_name or "leaves" in base_name or "vine" in base_name else TINT_GRASS
    rgb[opaque] = rgb[opaque] * (np.array(tint, dtype=np.float32) / 255.0)
    arr[..., :3] = np.clip(rgb, 0, 255).astype(np.uint8)
    return arr


# --------------------------------------------------------------------------- border

def add_outline(arr, rects):
    """Per-frame 1px hue-preserving darker border for full blocks.

    rects: list of (y0, x0, fh, fw). Frame layout comes from frame_rects(), so
    horizontal animations (e.g. 48x16) get one border per frame, not one around
    the whole strip. Transparent frame pixels are left transparent (no fake border).
    """
    opaque = arr[..., 3] > 96
    if not opaque.any():
        return arr
    avg = arr[..., :3][opaque].mean(axis=0)
    hue, sat, val = rgb_to_hsv(avg)
    border = hsv_to_rgb(hue, min(1.0, sat * 1.12 + 0.06), max(0.13, val * 0.52))
    out = arr.copy()
    for y0, x0, fh, fw in rects:
        tile = out[y0:y0 + fh, x0:x0 + fw]
        # only draw on pixels that already exist; never fake an opaque border
        for yy in (0, fh - 1):
            for xx in range(fw):
                if tile[yy, xx, 3] > 0:
                    tile[yy, xx, :3] = border
                    tile[yy, xx, 3] = max(int(tile[yy, xx, 3]), 210)
        for yy in range(1, fh - 1):
            for xx in (0, fw - 1):
                if tile[yy, xx, 3] > 0:
                    tile[yy, xx, :3] = border
                    tile[yy, xx, 3] = max(int(tile[yy, xx, 3]), 210)
    return out


# --------------------------------------------------------------------------- PBR

METAL_ID = {
    "iron": 230, "gold": 231, "aluminum": 232, "chrome": 233,
    "copper": 234, "lead": 235, "platinum": 236, "silver": 237,
}
SSS_RE = re.compile(r"leaves|ice|snow|slime|honey|coral| berries|sculk", re.I)
EMISSIVE_RE = re.compile(
    r"(lava|glowstone|sea_lantern|redstone_lamp_on|shroomlight|glow_lichen|"
    r"froglight|end_rod|beacon|campfire.*lit|candle.*lit|fire_|fire[0-9]|"
    r"soul_fire|lantern|torch|jack_o_lantern|nether_portal|respawn_anchor.*"
    r"(top|side)|lightning_rod|amethyst_cluster|sculk_sensor|nether_sprouts)", re.I)

# Outline modes:
#   "frame" - full cube texture filling the tile -> outline the tile perimeter
#   "none"  - sprite-shaped decorations and pure overlays -> no outline at all.
#             A silhouette outline was tried but replaced 53-100% of the few solid
#             pixels in these 16x16 sprites (highlights and flame tips were lost),
#             so it was dropped. Full PBR channels are still generated.
# Full blocks with sprite-like names (mushroom_block, bamboo_block, *_coral_block,
# crimson_stem, sea_lantern, jack_o_lantern ...) are deliberately NOT listed as sprites.
SPRITE_EXACT = {
    # torches & rods
    "torch", "soul_torch", "redstone_torch", "redstone_torch_off", "copper_torch",
    "end_rod", "lightning_rod", "lightning_rod_on", "exposed_lightning_rod",
    "weathered_lightning_rod", "oxidized_lightning_rod",
    # hanging lanterns (have collision, but sprite-shaped texture)
    "lantern", "soul_lantern", "copper_lantern", "exposed_copper_lantern",
    "weathered_copper_lantern", "oxidized_copper_lantern",
    # small mushrooms (mushroom blocks & stem are full solids -> frame)
    "brown_mushroom", "red_mushroom", "nether_sprouts", "shelf_mushroom_particle",
    # flowers & decorative plants
    "allium", "azure_bluet", "blue_orchid", "orange_tulip", "pink_tulip",
    "red_tulip", "white_tulip", "poppy", "dandelion", "golden_dandelion",
    "cornflower", "lily_of_the_valley", "wither_rose", "torchflower",
    "sunflower", "lilac", "rose_bush", "peony", "wildflowers", "wildflowers_stem",
    "pink_petals", "pink_petals_stem", "firefly_bush", "firefly_bush_emissive",
    # grasses / ferns / bushes / vines / aquatic plants
    "short_grass", "tall_grass_top", "tall_grass_bottom", "fern",
    "large_fern_top", "large_fern_bottom", "dead_bush", "bush", "vine",
    "lily_pad", "kelp", "kelp_plant", "sugar_cane",
    "cave_vines", "cave_vines_lit", "cave_vines_plant", "cave_vines_plant_lit",
    "twisting_vines", "twisting_vines_plant", "weeping_vines", "weeping_vines_plant",
    "chorus_plant", "chorus_flower", "chorus_flower_dead", "cactus_flower",
    "big_dripleaf", "big_dripleaf_stem", "big_dripleaf_top",
    "small_dripleaf", "small_dripleaf_stem_bottom", "small_dripleaf_stem_top",
    "small_dripleaf_top",
    # crop stems
    "melon_stem", "attached_melon_stem", "pumpkin_stem", "attached_pumpkin_stem",
    # flame overlays
    "fire_0", "fire_1", "soul_fire_0", "soul_fire_1",
    "campfire_fire", "soul_campfire_fire",
    # bamboo plant parts (bamboo_block etc. are full solids -> frame)
    "bamboo_stage0", "bamboo_stalk", "bamboo_singleleaf",
    "bamboo_small_leaves", "bamboo_large_leaves",
}
SPRITE_RE = [
    re.compile(r".*_sapling$"),
    re.compile(r"^(carrots|potatoes|beetroots|nether_wart|cocoa|sweet_berry_bush|"
               r"bamboo|torchflower_crop|shelf_mushroom)_stage\d+$"),
    re.compile(r"^pitcher_crop"),
    re.compile(r"^(dead_)?(brain|bubble|horn|tube|fire)_coral(_fan)?$"),
]
NO_OUTLINE_RE = re.compile(r"^destroy(_oit)?_stage_\d+$")


def outline_mode(name, arr=None, rects=None):
    """Return 'frame' for full blocks, 'none' for sprites and overlays.

    Besides the known sprite names, detect sprite-shaped textures automatically:
    if >25% of a frame's border pixels are transparent, a tile-perimeter outline
    would draw a box floating in empty space (e.g. stonecutter saw, flower pots).
    """
    if NO_OUTLINE_RE.match(name):
        return "none"
    if name in SPRITE_EXACT or any(r.match(name) for r in SPRITE_RE):
        return "none"
    if arr is not None and rects is not None:
        ratios = []
        for y0, x0, fh, fw in rects:
            tile = arr[y0:y0 + fh, x0:x0 + fw]
            border = np.concatenate([tile[0], tile[-1], tile[:, 0], tile[:, -1]])
            ratios.append(float((border[..., 3] < 128).mean()))
        if ratios and float(np.mean(ratios)) > 0.25:
            return "none"
    return "frame"


def classify(name, arr):
    """Return specular parameters. Never mutate a shared default object."""
    n = name.lower()
    p = dict(rough=0.82, f0=8, por=0.35, sss=False, metal=None, emissive=False)

    # raw_* must be checked before any *_block metal rule
    if n.startswith("raw_"):
        p.update(rough=0.88, f0=8)
        return p

    # explicit non-metals that contain metal words
    if n in ("coal_block", "coal_ore", "nether_quartz_ore", "quartz_block", "quartz_ore"):
        p.update(rough=0.78, f0=8)
        return p

    # solid metal blocks
    for key, mid in METAL_ID.items():
        if key + "_block" in n and not n.startswith("raw_"):
            p.update(rough=0.34 if "gold" not in n else 0.24,
                     f0=mid, metal=mid)
            if "oxidized_copper" in n or "weathered_copper" in n:
                p["rough"] = 0.74
            if "netherite" in n:
                p.update(f0=255, metal=255, rough=0.42)  # custom metal, albedo as F0
            return p

    # ores: only mineral specks become metallic
    ore_match = None
    for key, mid in METAL_ID.items():
        if key + "_ore" in n:
            ore_match = mid
            break
    if ore_match:
        opaque = arr[..., 3] > 96
        if opaque.any():
            med = np.median(arr[..., :3][opaque], axis=0)
            dist = np.linalg.norm(arr[..., :3].astype(np.float32) - med, axis=2)
            mask = dist > 34
            if not mask.any():
                mask = opaque
            p.update(rough=0.86, f0=8, metal_mask=(mask, ore_match))
        return p

    if "diamond" in n:
        p.update(rough=0.20, f0=12)
    if "emerald" in n:
        p.update(rough=0.22, f0=12)
    if "glass" in n or "water" in n:
        p.update(rough=0.05, f0=8, por=0.04)
    if "ice" in n:
        p.update(rough=0.14, f0=10, sss=True)
    if SSS_RE.search(n):
        p["sss"] = True
    if "wool" in n or "carpet" in n:
        p.update(rough=0.94, f0=6, por=0.62)
    if "stone" in n or "cobble" in n or "deepslate" in n:
        p.update(rough=0.86, f0=8, por=0.42)
    if EMISSIVE_RE.search(n):
        p.update(emissive=True, rough=min(p["rough"], 0.55))
    return p


def frame_rects(arr, meta):
    """Return (y0, x0, fh, fw) per animation frame.

    Minecraft animation layout:
      - vertical strip (default): frames stacked along height, each tile = full width
      - horizontal strip (wide texture, no height field): frames along width, tile = full height
    Layout is inferred from image shape; fBm / blur / normals must be computed PER FRAME
    so noise and gradients never bleed across the frame boundary.
    """
    h, w = arr.shape[:2]
    anim = (meta or {}).get("animation", {})
    explicit_h = int(anim.get("height", 0) or 0)
    if explicit_h > 0 and h % explicit_h == 0:
        fh, fw = explicit_h, w
        return [(y, 0, fh, fw) for y in range(0, h, fh)]
    if w > h and w % h == 0:  # horizontal strip: e.g. 48x16 lantern -> 3 frames
        fh, fw = h, h
        return [(0, x, fh, fw) for x in range(0, w, fw)]
    if h > w and h % w == 0:  # vertical strip: e.g. 16x512 water -> 32 frames
        fh, fw = w, w
        return [(y, 0, fh, fw) for y in range(0, h, fh)]
    return [(0, 0, h, w)]  # not an animation / irregular size: treat as one tile


def build_normal(arr, seed, rects=None):
    """RGBA normal map: R=nx, G=ny(DirectX green-down), B=material AO, A=POM height.

    Computed per animation frame; noise, blur and gradients wrap inside each frame only.
    """
    h, w = arr.shape[:2]
    rects = rects or [(0, 0, h, w)]
    out = np.empty((h, w, 4), dtype=np.uint8)
    for i, (y0, x0, fh, fw) in enumerate(rects):
        tile = arr[y0:y0 + fh, x0:x0 + fw].astype(np.float32)
        lum = (tile[..., 0] * 0.299 + tile[..., 1] * 0.587 + tile[..., 2] * 0.114) / 255.0
        blur = box_blur(lum, 2)
        noise = fbm(fh, fw, seed + i * 7919)
        height = np.clip(0.5 + 2.2 * (lum - blur) + 0.12 * (noise - 0.5), 0.0, 1.0)

        dx = (np.roll(height, -1, axis=1) - np.roll(height, 1, axis=1)) * 0.5
        dy = (np.roll(height, -1, axis=0) - np.roll(height, 1, axis=0)) * 0.5
        nx = -dx * 3.2
        ny = -dy * 3.2  # DirectX: green points DOWN, ny = -(dh/drow)
        inv = 1.0 / np.sqrt(nx * nx + ny * ny + 1.0)
        nx *= inv
        ny *= inv

        blur_h = box_blur(height, 2)
        ao = 1.0 - 0.72 * smoothstep(0.0, 0.11, blur_h - height)

        tile_out = np.empty((fh, fw, 4), dtype=np.uint8)
        tile_out[..., 0] = np.clip((nx * 0.5 + 0.5) * 255.0, 0, 255)
        tile_out[..., 1] = np.clip((ny * 0.5 + 0.5) * 255.0, 0, 255)
        tile_out[..., 2] = np.clip(ao * 255.0, 1, 255)
        tile_out[..., 3] = np.clip(160.0 + height * 95.0, 1, 255)  # shallow POM
        out[y0:y0 + fh, x0:x0 + fw] = tile_out
    return out


def build_specular(arr, name, seed, rects=None):
    """RGBA specular map: R=smoothness, G=F0/metal ID, B=porosity|SSS, A=emission.

    Material class comes from the whole texture; per-pixel fields are generated per frame.
    """
    h, w = arr.shape[:2]
    rects = rects or [(0, 0, h, w)]
    p = classify(name, arr)
    out = np.empty((h, w, 4), dtype=np.uint8)
    for i, (y0, x0, fh, fw) in enumerate(rects):
        tile = arr[y0:y0 + fh, x0:x0 + fw]
        g = np.full((fh, fw), max(1, p["f0"]), dtype=np.float32)
        if p.get("metal_mask") is not None:
            mask, mid = p["metal_mask"]
            # mask may cover the full strip; sample the same region
            sub = mask[y0:y0 + fh, x0:x0 + fw] if mask.shape[:2] == (h, w) else None
            if sub is not None:
                g[sub] = mid
        noise = fbm(fh, fw, (seed ^ 0x9E3779B9) + i * 7919)
        rough = np.clip(p["rough"] + 0.06 * (noise - 0.5), 0.02, 1.0)
        smooth = np.clip(1.0 - np.sqrt(rough), 0.0, 1.0)
        if p["sss"]:
            b = np.clip(65.0 + 170.0 * noise, 65, 255)
        else:
            b = np.clip(p["por"] * 64.0 * (0.7 + 0.6 * noise), 0, 64)
        alpha = tile[..., 3].astype(np.float32) / 255.0
        hard = np.clip((alpha - 0.10) / 0.15, 0.0, 1.0)
        smooth = smooth * (0.25 + 0.75 * hard)
        emission = np.zeros((fh, fw), dtype=np.float32)
        if p["emissive"]:
            lum = np.clip((tile[..., 0] * 0.299 + tile[..., 1] * 0.587 + tile[..., 2] * 0.114) / 255.0, 0, 1)
            emission = np.clip(120.0 + 130.0 * lum, 1, 254) * hard
        tile_out = np.empty((fh, fw, 4), dtype=np.uint8)
        tile_out[..., 0] = np.clip(smooth * 255.0, 0, 255)
        tile_out[..., 1] = np.clip(g, 1, 255)
        tile_out[..., 2] = np.clip(b, 0, 255)
        tile_out[..., 3] = np.clip(emission, 0, 254)  # 255 is ignored by shaders
        out[y0:y0 + fh, x0:x0 + fw] = tile_out
    return out


def build_emissive(arr, name):
    if not classify(name, arr)["emissive"]:
        return None
    out = np.zeros_like(arr)
    out[..., :3] = arr[..., :3]
    out[..., 3] = 255  # fully opaque; black contributes nothing under additive blend
    return out


# --------------------------------------------------------------------------- preview

def preview_pbr(albedo, nmap, smap):
    """Approximate labPBR rasterization for visual QA (Y-up lighting)."""
    a = albedo[..., :3].astype(np.float32) / 255.0
    n = nmap[..., :3].astype(np.float32) / 255.0 * 2.0 - 1.0
    n[..., 1] *= -1.0  # flip green to Y-up before lighting
    n /= np.maximum(np.linalg.norm(n, axis=2, keepdims=True), 1e-6)

    smooth = smap[..., 0].astype(np.float32) / 255.0
    rough = np.clip((1.0 - smooth) ** 2, 0.02, 1.0)
    g = smap[..., 1].astype(np.float32)

    metal = np.where(g >= 230, np.where(g == 255, 1.0, 1.0), 0.0)[..., None]
    f0 = 0.04 * (1.0 - metal) + a * metal

    L = np.array([0.45, 0.78, 0.44], dtype=np.float32)
    L /= np.linalg.norm(L)
    V = np.array([0.0, 0.0, 1.0], dtype=np.float32)
    Hv = L + V
    Hv /= np.linalg.norm(Hv)

    ndl = np.clip(np.sum(n * L, axis=2), 0, 1)[..., None]
    ndh = np.clip(np.sum(n * Hv, axis=2), 0, 1)[..., None]
    expo = np.clip(2.0 / (rough ** 2) - 2.0, 2, 220)
    spec = f0 * ((ndh[..., 0] ** expo)[..., None]) * (expo[..., None] + 8.0) / 8.0
    sky = np.array([0.55, 0.68, 0.88], dtype=np.float32)[None, None, :]
    env = sky * f0 * (0.35 + 0.65 * smooth[..., None]) * 1.4
    emit = (smap[..., 3].astype(np.float32) / 255.0)[..., None] * a * 2.0

    lit = a * (0.22 + 0.78 * ndl) + spec + env + emit
    return np.clip(lit * 255.0, 0, 255).astype(np.uint8)


def make_preview(samples, store, path):
    cols = ["albedo", "normal", "smoothness", "labPBR lit"]
    scale = 5
    tw = 16 * scale
    pad = 8
    header = 26
    W = len(cols) * tw + (len(cols) + 1) * pad
    H = header + len(samples) * (tw + pad) + pad
    img = Image.new("RGB", (W, H), (26, 28, 34))
    d = ImageDraw.Draw(img)
    font = ImageFont.load_default()
    for ci, c in enumerate(cols):
        d.text((pad + ci * (tw + pad) + 4, 6), c, fill=(220, 226, 238), font=font)
    for ri, name in enumerate(samples):
        data = store[name]
        a = data["albedo"]
        n = data["n"]
        s = data["s"]
        lit = preview_pbr(a, n, s)
        tiles = [a[..., :3], n[..., :3], np.repeat(s[..., :1], 3, axis=2), lit]
        y = header + ri * (tw + pad)
        d.text((pad, y - 11), name, fill=(150, 160, 180), font=font)
        for ci, tile in enumerate(tiles):
            src = Image.fromarray(tile[:16, :16], "RGB").resize((tw, tw), Image.Resampling.NEAREST)
            img.paste(src, (pad + ci * (tw + pad), y))
    img.save(path)
    return path


def make_icon(samples, store, path):
    size = 64
    img = Image.new("RGB", (size, size), (20, 22, 28))
    for i, name in enumerate(samples[:16]):
        data = store[name]
        col = i % 4
        row = i // 4
        if row < 2:
            tile = data["albedo"][:16, :16, :3]
        else:
            tile = preview_pbr(data["albedo"][:16, :16], data["n"][:16, :16], data["s"][:16, :16])[:16, :16]
        img.paste(Image.fromarray(tile, "RGB"), (col * 16, row * 16))
    img.save(path)
    return path


# --------------------------------------------------------------------------- main

def main():
    z = zipfile.ZipFile(JAR)
    names = [n for n in z.namelist() if n.startswith(PREFIX) and n.endswith(".png")]
    print(f"[i] {len(names)} block textures found", flush=True)

    full = os.path.join(BUILD, "full")
    os.makedirs(os.path.join(full, "assets/minecraft/textures/block"), exist_ok=True)
    os.makedirs(os.path.join(full, "assets/minecraft/textures"), exist_ok=True)

    store = {}
    copied_mcmeta = 0
    for idx, path in enumerate(names, 1):
        base = os.path.basename(path)[:-4]
        stem = path[len(PREFIX):]
        raw = z.read(path)
        mcmeta_path = path + ".mcmeta"
        mcmeta_bytes = z.read(mcmeta_path) if mcmeta_path in z.namelist() else None

        im = Image.open(io.BytesIO(raw)).convert("RGBA")
        arr = np.array(im, dtype=np.uint8)
        h, w = arr.shape[:2]

        meta = json.loads(mcmeta_bytes) if mcmeta_bytes else {}
        rects = frame_rects(arr, meta)

        arr = apply_biome_tint(arr, base)
        if outline_mode(base, arr, rects) == "frame":
            arr = add_outline(arr, rects)

        sd = seed_of(base)
        nmap = build_normal(arr, sd, rects)
        smap = build_specular(arr, base, sd, rects)
        emap = build_emissive(arr, base)

        # write Full albedo
        Image.fromarray(arr, "RGBA").save(os.path.join(full, "assets/minecraft/textures/block", stem))
        for suffix, data in (("_n", nmap), ("_s", smap), ("_e", emap)):
            if data is None:
                continue
            target = os.path.join(full, "assets/minecraft/textures/block", base + suffix + ".png")
            Image.fromarray(data, "RGBA").save(target)
        # albedo animation metadata (was missing from v1 - froze all animated blocks)
        if mcmeta_bytes:
            with open(os.path.join(full, "assets/minecraft/textures/block", stem + ".mcmeta"), "wb") as f:
                f.write(mcmeta_bytes)
            copied_mcmeta += 1
        for suffix in ("_n", "_s", "_e"):
            if suffix == "_e" and emap is None:
                continue
            if mcmeta_bytes:
                target = os.path.join(full, "assets/minecraft/textures/block", base + suffix + ".png.mcmeta")
                with open(target, "wb") as f:
                    f.write(mcmeta_bytes)
                copied_mcmeta += 1

        if base in SAMPLES:
            store[base] = dict(albedo=arr, n=nmap, s=smap)

        if idx % 250 == 0:
            print(f"[i] {idx}/{len(names)}", flush=True)

    # pack metadata
    mcmeta = {
        "pack": {
            "pack_format": 97,
            "min_format": [69, 0],
            "max_format": [97, 1],
            "description": "LivelyPBR:Fantasy",
        }
    }
    props = "format=lab-pbr/1.3\n"
    with open(os.path.join(full, "pack.mcmeta"), "w", encoding="utf-8") as f:
        json.dump(mcmeta, f, ensure_ascii=False, indent=2)
        f.write("\n")
    with open(os.path.join(full, TEXPROPS), "w", encoding="utf-8") as f:
        f.write(props)

    samples_present = [s for s in SAMPLES if s in store]
    icon = make_icon(samples_present, store, os.path.join(ROOT, "pack.png"))
    import shutil
    shutil.copy(icon, os.path.join(full, "pack.png"))
    preview = make_preview(samples_present, store, os.path.join(ROOT, "preview.png"))

    # hard validation
    errors = []
    for root, label in ((full, "full"),):
        bdir = os.path.join(root, "assets/minecraft/textures/block")
        for fn in os.listdir(bdir):
            if not fn.endswith(".png") or fn.endswith(".png.mcmeta"):
                continue
            im = Image.open(os.path.join(bdir, fn))
            if im.mode != "RGBA":
                errors.append(f"{label}:{fn} mode={im.mode}")
            a = np.array(im)
            if fn.endswith("_s.png") and (a[..., 1].min() < 1 or a[..., 3].max() > 254):
                errors.append(f"{label}:{fn} bad _s channels")
            if fn.endswith("_n.png") and (a[..., 2].min() < 1 or a[..., 3].min() < 1):
                errors.append(f"{label}:{fn} bad _n channels")
        for fn in ("pack.mcmeta", TEXPROPS):
            p = os.path.join(root, fn)
            if fn.endswith(".mcmeta"):
                with open(p, encoding="utf-8") as f:
                    json.load(f)
    if errors:
        print("[!] validation errors:", file=sys.stderr)
        for e in errors[:30]:
            print("   ", e, file=sys.stderr)
        sys.exit(1)
    print(f"[ok] validation passed, copied {copied_mcmeta} animation mcmeta files", flush=True)

    os.makedirs(OUT, exist_ok=True)
    archives = []
    for root, label in ((full, "LivelyPBR-Fantasy"),):
        dest = os.path.join(OUT, f"{label}-26.3.zip")
        with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zz:
            for cur, _, fs in os.walk(root):
                for fn in fs:
                    fp = os.path.join(cur, fn)
                    zz.write(fp, os.path.relpath(fp, root))
        archives.append(dest)
        print(f"[ok] {dest} ({os.path.getsize(dest)/1024/1024:.1f} MB)", flush=True)
    print(f"[ok] preview: {preview}", flush=True)
    print(f"[ok] icon: {icon}", flush=True)


SAMPLES = [
    "grass_block_top", "stone", "oak_log", "iron_block", "gold_block",
    "diamond_ore", "glass", "oak_leaves", "glowstone", "copper_block",
    "cobblestone", "water_still", "snow_block", "honey_block",
]

if __name__ == "__main__":
    main()
