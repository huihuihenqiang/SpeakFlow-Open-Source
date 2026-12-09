"""Build the stop-motion hosts' registered replacement face atlas.

python scripts/build_host_expressions.py
python scripts/build_host_expressions.py --pack DIR  # master/open/round/blink.png

The source pack contains only original artwork patches in source coordinates.
Pillow, NumPy and SciPy are build-time dependencies.
"""
import argparse
from pathlib import Path

import numpy as np
from PIL import Image
from scipy.ndimage import map_coordinates
from scipy.spatial import Delaunay

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "docs/artwork/host-v2-expression-source.webp"
OUTPUT = ROOT / "web/studio/host-v2-expressions.webp"
SIZE = (1672, 941)
TILE_W, TILE_H, STEPS = 208, 144, 9
ROUND_STEPS = 5
# Each line measures the corner-to-corner x grid and top edge, upper seam,
# lower seam and bottom edge of the sculpted lips, all in master-image pixels.
HOSTS = [
    dict(
        mouth=(477, 299, 150, 127), eyes=(423, 200, 188, 107), brow=(415, 151, 190, 106),
        rest=[
            [509,522,537,555,572,586,595], [334.2,336.1,335.9,330.4,325,320,310.8],
            [335.2,337.8,338.2,335.8,332.9,325,314.4],
            [335.8,338.3,339.1,336.8,333.7,326,315.2],
            [336.2,341,344,347.5,344.2,336,318.5]],
        open=[
            [509,522,537,555,572,586,595], [336.2,335.6,329.9,324.9,320.2,315,308.8],
            [337.2,338,335.9,332.6,327.7,320.7,314.8],
            [338.3,353.8,364.6,370.2,370.5,361.7,318.8],
            [339.1,357.2,371.1,380.4,380.4,374,329]],
        round=[
            [559,565,570,576,582,587,593], [341.6,330,325,322,319,319,324],
            [342.6,341.5,339.7,333.3,330.6,331.5,332],
            [343,342.1,341.3,344.1,343.6,335.3,332.6],
            [344.2,350.3,353.2,355.4,353.6,347.2,335]],
        jaw=[(504,362, 505,376, 504,364), (539,380, 539,407, 540,381),
             (569,378, 570,406, 570,383), (592,364, 594,392, 593,371)],
        lids=[
            # x, visible upper eyelid, visible lower eyelid, final eyelid seam.
            ([436,445,457,472,488,503,512], [274,264,257,253,249,252,269],
             [276,279,284,288,285,279,271], [275,283,287,288,285,279,270]),
            ([556,560,567,576,586,593,598], [248,235,223,214,211,215,229],
             [251,253,254,251,247,240,231], [250,255,255,252,248,243,231]),
        ],
        eyebrows=[([429,438,454,475,494,501],[238,225,218,211,206,205]),
                  ([538,548,558,569,578,585],[193,183,178,177,181,189])],
    ),
    dict(
        mouth=(1044, 307, 145, 139), eyes=(1053, 198, 176, 116), brow=(1063, 164, 177, 105),
        rest=[
            [1072,1085,1101,1117,1133,1147,1160], [326,334,340,343,345,344.8,340.6],
            [328.2,339,345.1,348.4,349.7,348,343.4],
            [328.7,339.6,346.1,349.4,350.3,348.5,344.3],
            [331,345.4,352.3,354.6,353.1,350,345.1]],
        open=[
            [1072,1085,1101,1117,1133,1147,1160], [321.7,329.8,333.7,337.3,339.4,340.1,343],
            [325.1,335.8,339,341.7,343.7,344.8,344.9],
            [327,375.5,384.4,381.4,373.3,359.9,346.6],
            [333.5,385.7,392.2,387.2,377.8,363.5,347.6]],
        round=[
            [1073,1078,1083,1090,1096,1101,1106], [339.2,332,330.6,331.7,336.3,342.3,349.9],
            [341.8,340.1,340.4,342.4,347.2,351.6,352.8],
            [342.7,344.7,350.5,353.2,353.7,353,353.4],
            [349.4,359.9,364.3,364.9,361.3,357.4,353.8]],
        jaw=[(1061,367, 1064,388, 1061,371), (1075,393, 1076,421, 1076,398),
             (1102,401, 1105,430, 1104,406), (1137,397, 1142,418, 1140,399)],
        lids=[
            ([1068,1073,1079,1086,1093,1101,1109], [241,227,220,218,221,228,248],
             [243,247,252,255,257,258,251], [243,250,253,255,257,258,256]),
            ([1154,1159,1170,1181,1195,1206,1212], [273,263,256,255,260,270,281],
             [275,279,284,289,293,290,283], [275,281,287,291,293,292,288]),
        ],
        eyebrows=[([1075,1083,1093,1106,1115,1122],[199,188,189,196,201,207]),
                  ([1158,1168,1182,1197,1212,1227],[225,222,229,234,242,253])],
    ),
]
PARTS = ["mouth", "eyes", "brow"]
POSES = ["master", "open", "round", "blink"]


def pack(originals):
    # The wide shots contain much unused scenery. Archive only samples required
    # for a deterministic rebuild, including a margin for bilinear interpolation.
    out = Image.new("RGB", ((TILE_W+8)*4, (TILE_H+8)*6))
    for col, name in enumerate(POSES):
        with Image.open(originals / (name + ".png")) as file:
            if abs(file.width-SIZE[0]) > 1 or file.height != SIZE[1]:
                raise ValueError("Puppet artwork must use the calibrated studio geometry")
            im = file.convert("RGB").resize(SIZE, Image.Resampling.BICUBIC)
            for i, host in enumerate(HOSTS):
                for j, part in enumerate(PARTS):
                    if (name in ("open", "round") and part != "mouth") or (name == "blink" and part != "eyes"):
                        continue
                    x, y, w, h = host[part]
                    rect = (x-3, y-3, x+w+3, y+h+3)
                    out.paste(im.crop(rect), (col*(TILE_W+8), (i*3+j)*(TILE_H+8)))
    out.save(SOURCE, lossless=True, method=6)


def pixels(sheet, host_index, part, pose):
    """Unpack source patch with its local-to-master origin."""
    x, y, w, h = HOSTS[host_index][part]
    left, top = POSES.index(pose)*(TILE_W+8), (host_index*3 + PARTS.index(part))*(TILE_H+8)
    rgb = np.array(sheet.crop((left, top, left+w+6, top+h+6)), dtype=np.float32)
    return rgb, np.array([x-3, y-3])


def sample(photo, xy):
    rgb, origin = photo
    coords = (xy-origin)[..., ::-1].transpose(2, 0, 1)
    return np.stack([map_coordinates(rgb[..., i], coords, order=1, mode="nearest") for i in range(3)], axis=-1)


def grid(rect):
    x, y, w, h = rect
    yy, xx = np.mgrid[y:y+h, x:x+w]
    return np.stack([xx, yy], axis=-1).astype(float)


def smooth(t):
    t = np.clip(t, 0, 1)
    return t*t*(3-2*t)


def sprite(rgb, alpha):
    rgba = np.dstack([np.clip(rgb, 0, 255), np.clip(alpha,0,1)*255])
    return Image.fromarray(rgba.astype(np.uint8), "RGBA")


def vertices(shape, box, jaw):
    xs, *curves = shape
    vertices = [(x, y) for x, row in zip(xs, zip(*curves)) for y in row]
    x, y, w, h = box
    edges = [(x+fx*(w-1), y+fy*(h-1)) for fx, fy in
             [(0,0),(.5,0),(1,0),(1,.5),(1,1),(.5,1),(0,1),(0,.5)]]
    return np.asarray(vertices + edges + list(jaw))


def mouth(rest, opened, rounded, rig, rounding, amount):
    box = rig["mouth"]
    base = vertices(rig["rest"], box, [j[:2] for j in rig["jaw"]])
    wide = vertices(rig["open"], box, [j[2:4] for j in rig["jaw"]])
    round_pose = vertices(rig["round"], box, [j[4:] for j in rig["jaw"]])
    end = wide*(1-rounding) + round_pose*rounding
    target = base*(1-amount) + end*amount
    xy = grid(box)
    mesh = Delaunay(target)
    idx = mesh.find_simplex(xy)
    transform = mesh.transform[idx]
    weights = np.einsum("...ij,...j->...i", transform[..., :2, :], xy-transform[..., 2, :])
    weights = np.concatenate([weights, 1-weights.sum(axis=-1, keepdims=True)], axis=-1)
    corners = mesh.simplices[idx]
    a = sample(rest, np.einsum("...i,...ij->...j", weights, base[corners]))
    b = np.zeros_like(a)
    # Align both sculpts to the intermediate lip and jaw geometry before
    # blending the textures. Mixing the raw images doubles the lip edges.
    if rounding < 1:
        b += (1-rounding)*sample(opened, np.einsum("...i,...ij->...j", weights, wide[corners]))
    if rounding > 0:
        b += rounding*sample(rounded, np.einsum("...i,...ij->...j", weights, round_pose[corners]))
    x, y = xy[...,0], xy[...,1]
    top, bottom = target[1:28:4], target[2:28:4]
    upper = np.interp(x, top[:,0], top[:,1])
    lower = np.interp(x, bottom[:,0], bottom[:,1])
    inside = np.clip(np.minimum(y-upper,lower-y)+.5,0,1)
    mix = (amount + inside*(1-amount))[...,None]
    bx, by, w, h = box
    edge = np.minimum.reduce([x-bx, y-by, bx+w-1-x, by+h-1-y])
    return sprite(a*(1-mix)+b*mix, smooth(edge/11))


def eyes(rest, closed, rig, amount):
    xy = grid(rig["eyes"])
    x, y = xy[...,0], xy[...,1]
    neutral = sample(rest, xy)
    out = neutral.copy()
    alpha = np.zeros_like(y)
    for xs, top, bottom, seam in rig["lids"]:
        u = np.interp(x, xs, top)
        l = np.interp(x, xs, bottom)
        s = np.interp(x, xs, seam)
        lid = u + (s-u)*amount
        floor = l+(s-l)*amount
        # The iris retains its size underneath an advancing opaque clay eyelid.
        # Move the closed replacement lid such that its lash remains on the edge.
        upper = xy.copy()
        upper[...,1] += (s-lid)*np.clip((y-(u-14))/(lid-u+14.01),0,1)
        lower = xy.copy()
        lower[...,1] += (l-floor)*np.clip(((l+14)-y)/(l-floor+14.01),0,1)
        top_mix = smooth((lid-y+1.4)/2.8)
        lower_mix = smooth((y-floor+1)/2)
        endpoint = smooth((amount-.73)/.27)
        skin = sample(closed, upper)*top_mix[...,None] + neutral*(1-top_mix[...,None])
        skin = skin*(1-lower_mix[...,None]) + sample(rest, lower)*lower_mix[...,None]
        skin = skin*(1-endpoint) + sample(closed, xy)*endpoint
        mask = smooth((x-xs[0]+7)/8)*smooth((xs[-1]+7-x)/8)
        mask *= smooth((y-(u-15))/8)*smooth((l+13-y)/8)
        out = out*(1-mask[...,None])+skin*mask[...,None]
        alpha = np.maximum(alpha, mask)
    return sprite(out, alpha)


def brows(rest, rig, amount):
    # The small stretch around each sculpted brow moves its hardened clay contour
    # and surrounding skin together, so no outline doubles at the neutral position.
    xy = grid(rig["brow"])
    x, y = xy[...,0], xy[...,1]
    displacement = np.zeros_like(y)
    for n, (xs, ys) in enumerate(rig["eyebrows"]):
        center = np.interp(x, xs, ys)
        span = smooth((x-xs[0]+7)/13)*smooth((xs[-1]+7-x)/13)
        falloff = np.exp(-((y-center)/12)**2) * span
        displacement += falloff * amount * (4.4 if n else 3.2)
    moved = xy.copy()
    moved[...,1] += displacement
    return sprite(sample(rest, moved), smooth(displacement / .7))


def build():
    with Image.open(SOURCE) as sheet:
        rows_per_actor = ROUND_STEPS+2
        atlas = Image.new("RGBA", (TILE_W*STEPS, TILE_H*rows_per_actor*len(HOSTS)))
        for i, host in enumerate(HOSTS):
            neutral = {part: pixels(sheet,i,part,"master") for part in PARTS}
            opened = pixels(sheet,i,"mouth","open")
            rounded = pixels(sheet,i,"mouth","round")
            shut = pixels(sheet,i,"eyes","blink")
            for n in range(1, STEPS):
                amount = n/(STEPS-1)
                tiles = [
                    mouth(neutral["mouth"], opened, rounded, host, r/(ROUND_STEPS-1), amount)
                    for r in range(ROUND_STEPS)
                ]
                tiles.extend([eyes(neutral["eyes"], shut, host, amount), brows(neutral["brow"], host, amount)])
                for row, tile in enumerate(tiles):
                    atlas.paste(tile, (n*TILE_W, (i*rows_per_actor+row)*TILE_H))
        atlas.save(OUTPUT, quality=94, method=6, exact=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pack", type=Path)
    args = parser.parse_args()
    if args.pack:
        pack(args.pack)
    build()
