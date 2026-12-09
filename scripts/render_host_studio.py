"""Render the tactile two-host set. Requires Node, FFmpeg, NumPy and OpenCV.

Usage: python scripts/render_host_studio.py [layer-directory] [output-directory]
Layer plates (background, emma, alex, foreground) are aligned at 1672 × 941.
Use RGBA PNGs or WebPs. Node evaluates the same rig as the mobile player.
"""

import argparse
import json
import subprocess
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
SIZE = (960, 540)
RIG = """
import {actorPose,cycle,gates} from './web/host-rig.mjs';
const frames=Array.from({length:cycle*12},(_,n)=>['Emma','Alex'].map(actor=>actorPose(actor,n/12)));
console.log(JSON.stringify({gates,frames}));
"""


def read_plate(folder, name):
    file = next(
        p
        for extension in ("webp", "png")
        if (p := folder / f"{name}.{extension}").is_file()
    )
    plate = cv2.imread(str(file), cv2.IMREAD_UNCHANGED)
    if plate.shape[:2] != (941, 1672):
        raise ValueError(f"Unexpected source registration in {file}")
    if plate.ndim == 3 and plate.shape[2] == 4:
        # Premultiplied sampling ensures transparent edges retain the felt colour.
        a = plate[:, :, 3:4].astype(np.float32) / 255
        plate[:, :, :3] = np.round(plate[:, :, :3] * a).astype(np.uint8)
    return plate


def smooth(a, b, value):
    t = np.clip((value - a) / (b - a), 0, 1)
    return t * t * (3 - 2 * t)


def body_weights(index, x, y):
    """Skin weights in the original set. A rigid head and articulated hands connect to the shoulders."""
    if index == 0:
        head = smooth(211, 298, x) * (1 - smooth(368, 466, y))
        # Wrist and forearm maintain contact at the cuff, while the near palm lifts.
        hand = (1 - smooth(212, 307, x)) * (1 - smooth(527, 687, y))
        planted = smooth(585, 704, y) * smooth(275, 397, x)
    else:
        head = (
            smooth(965, 1064, x)
            * (1 - smooth(1330, 1444, x))
            * (1 - smooth(397, 485, y))
        )
        hand = smooth(570, 689, y) * smooth(991, 1135, x) * (1 - smooth(1358, 1411, x))
        planted = smooth(683, 748, y) * (1 - hand)
    hand *= 1 - head
    planted *= (1 - hand) * (1 - head)
    body = (1 - head - hand - planted) * (1 - smooth(699, 775, y))
    return head, hand, body


def offset(matrix, x, y):
    a, b, c, d, e, f = matrix
    return (a - 1) * x + c * y + e, b * x + (d - 1) * y + f


def inverse_skin(index, pose, grid_x, grid_y):
    # Invert the gently blended motion on a coarse regular grid, resampled below.
    x, y = grid_x, grid_y
    for _ in range(5):
        weights = body_weights(index, x, y)
        dx, dy = 0, 0
        for part, w in zip(("head", "hand", "body"), weights):
            mx, my = offset(pose[part], x, y)
            dx += w * mx
            dy += w * my
        x, y = grid_x - dx, grid_y - dy
    return x - grid_x, y - grid_y


def over(background, foreground):
    return cv2.add(
        foreground[:, :, :3],
        np.round(
            background * (1 - foreground[:, :, 3:4].astype(np.float32) / 255)
        ).astype(np.uint8),
    )


def render(out, shot, gate, plates, frames):
    x, y, w, h = gate
    width, height = SIZE

    # The two coordinate grids share all pixel centres when resized with OpenCV.
    def coords(nx, ny):
        xx = (np.arange(nx, dtype=np.float32) + 0.5) * w / nx + x - 0.5
        yy = (np.arange(ny, dtype=np.float32) + 0.5) * h / ny + y - 0.5
        return np.meshgrid(xx, yy)

    base_x, base_y = coords(width, height)
    grid = coords(120, 68)
    static = cv2.remap(plates["background"], base_x, base_y, cv2.INTER_LINEAR)
    foreground = cv2.remap(plates["foreground"], base_x, base_y, cv2.INTER_LINEAR)
    target = out / f"host-v2-{'room' if shot == 'wide' else shot}"
    command = [
        "ffmpeg",
        "-y",
        "-loglevel",
        "error",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "bgr24",
        "-s",
        f"{width}x{height}",
        "-r",
        "12",
        "-i",
        "pipe:0",
        "-an",
        "-vf",
        "fps=24,scale=out_color_matrix=bt709",
        "-c:v",
        "libx264",
        "-crf",
        "25",
        "-preset",
        "medium",
        "-profile:v",
        "baseline",
        "-level:v",
        "3.1",
        "-pix_fmt",
        "yuv420p",
        "-colorspace",
        "bt709",
        "-color_primaries",
        "bt709",
        "-color_trc",
        "bt709",
        "-threads",
        "2",
        "-g",
        "96",
        "-movflags",
        "+faststart",
        str(target.with_suffix(".mp4")),
    ]
    with subprocess.Popen(command, stdin=subprocess.PIPE) as encoder:
        for n, poses in enumerate(frames):
            frame = static
            for i, actor in enumerate(("emma", "alex")):
                if shot != "wide" and shot != actor:
                    # The very edge of the neighbouring puppet may enter a close-up.
                    neighbour = cv2.remap(
                        plates[actor], base_x, base_y, cv2.INTER_LINEAR
                    )
                    frame = over(frame, neighbour)
                    continue
                dx, dy = inverse_skin(i, poses[i], *grid)
                mx = base_x + cv2.resize(dx, SIZE, interpolation=cv2.INTER_CUBIC)
                my = base_y + cv2.resize(dy, SIZE, interpolation=cv2.INTER_CUBIC)
                puppet = cv2.remap(plates[actor], mx, my, cv2.INTER_LINEAR)
                frame = over(frame, puppet)
            frame = over(frame, foreground)
            if n == 0:
                cv2.imwrite(
                    str(target.with_suffix(".webp")),
                    frame,
                    [cv2.IMWRITE_WEBP_QUALITY, 88],
                )
            encoder.stdin.write(frame.tobytes())
        encoder.stdin.close()
        if encoder.wait():
            raise RuntimeError(f"{shot} encoder failed")
    print(f"{target.name} encoded", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "layers", type=Path, nargs="?", default=ROOT / "docs/artwork/hosts"
    )
    parser.add_argument("output", type=Path, nargs="?", default=ROOT / "web/studio")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    cv2.setNumThreads(2)
    rig = json.loads(
        subprocess.check_output(["node", "--input-type=module", "-e", RIG], cwd=ROOT)
    )
    plates = {
        k: read_plate(args.layers, k)
        for k in ("background", "emma", "alex", "foreground")
    }
    for name, gate in rig["gates"].items():
        render(args.output, name, gate, plates, rig["frames"])
