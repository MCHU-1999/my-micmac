#!/usr/bin/env python3
"""Copy a MicMac orientation from ellipsoidal heights to altitudes (NGF-IGN69), with RAF20.

Usage:
  pixi run python3 ori_to_altitude.py <project_dir> [--ori Compense-Figee5] [--out NAME]

Reads  <project_dir>/Ori-<ori>/            (Lambert-93 X Y + ellipsoidal height h)
Writes <project_dir>/Ori-<out>/            default out = <ori>-IGN69
       altitude H = h - N, N = RAF20 geoid height at the camera centre (~49 m in Toulouse)

Then run Malt / C3DC / PIMs2Mnt on Ori-<out>: every product (DSM, ortho, point cloud) comes
out in altitudes directly, and dsm_to_altitude.sh is no longer needed. Use these products
with EPSG:2154+5720 (Lambert-93 + NGF-IGN69 height).

What changes, in each Orientation-*.xml:
  Centre z, AltiSol   minus N
  Verif/Appuis/Ter z  minus the same N, so MicMac's self-check (Tol) still passes
  FileInterne         Ori-<ori>/... -> Ori-<out>/... so the new folder stands alone
Rotations, calibration, ImSec-*, FileImSel.xml are copied unchanged. The Pt3dIm-*.dat and
Pts3d.dat files (Apero's tie-point export, in ellipsoidal heights) are not copied: the dense
matching tools don't read them.

Each camera is shifted by its own N. N changes a few cm per km, so this is the same as
correcting every product pixel by pixel, to within a few millimetres.

N comes from fr_ign_RAF20.tif next to this script (set RAF20=/path/to/grid for another
copy), through PROJ's cct (in the pixi environment). The original Ori folder is not touched.
"""
import argparse
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

# Lambert-93 -> geographic, then the geoid lookup. With multiplier=-1, z_out = z_in - N,
# so feeding z = 0 returns -N.
L93_INV = ("+proj=lcc +lat_0=46.5 +lon_0=3 +lat_1=49 +lat_2=44 "
           "+x_0=700000 +y_0=6600000 +ellps=GRS80")
SKIP = re.compile(r"^(Pt3dIm-.*|Pts3d)\.dat$")
NUM = r"[-+0-9.eE]+"


def geoid_heights(xy, grid):
    """N at each (x, y) in Lambert-93, from cct with the RAF20 grid."""
    pipe = (f"+proj=pipeline +step +inv {L93_INV} "
            f"+step +proj=vgridshift +grids={grid} +multiplier=-1")
    stdin = "".join(f"{x!r} {y!r} 0\n" for x, y in xy)
    out = subprocess.run(["cct", "-d", "6", *pipe.split()], input=stdin,
                         capture_output=True, text=True, check=True).stdout
    n = [-float(line.split()[2]) for line in out.splitlines() if line.strip()]
    if len(n) != len(xy) or any(v != v or abs(v) > 1e3 for v in n):   # nan / inf
        sys.exit("cct gave no geoid height for some cameras: outside the RAF20 grid?")
    return n


def fmt(v):
    return repr(float(v))   # full precision, as MicMac writes them


def shift_z(text, tag, n):
    """Subtract n from the 3rd value of every <tag>x y z</tag>."""
    def sub(m):
        x, y, z = m.group(2).split()
        return f"{m.group(1)}{x} {y} {fmt(float(z) - n)}{m.group(3)}"
    return re.sub(rf"(<{tag}>)\s*({NUM}\s+{NUM}\s+{NUM})\s*(</{tag}>)", sub, text)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("project_dir")
    ap.add_argument("--ori", default="Compense-Figee5", help="input orientation (no Ori- prefix)")
    ap.add_argument("--out", help="output orientation name (default <ori>-IGN69)")
    a = ap.parse_args()

    out_name = a.out or f"{a.ori}-IGN69"
    proj = Path(a.project_dir).resolve()
    src, dst = proj / f"Ori-{a.ori}", proj / f"Ori-{out_name}"
    grid = Path(os.environ.get("RAF20", Path(__file__).resolve().parent / "fr_ign_RAF20.tif"))

    if shutil.which("cct") is None:
        sys.exit("Missing cct (PROJ): run with `pixi run python3 ...`")
    if not grid.is_file():
        sys.exit(f"Geoid grid not found: {grid}")
    if not src.is_dir():
        sys.exit(f"No {src}")
    if dst.exists():
        sys.exit(f"{dst} already exists - delete it first to rebuild")

    oris = sorted(src.glob("Orientation-*.xml"))
    if not oris:
        sys.exit(f"No Orientation-*.xml in {src}")

    texts, centres = [], []
    for f in oris:
        t = f.read_text()
        m = re.search(rf"<Centre>\s*({NUM})\s+({NUM})\s+{NUM}\s*</Centre>", t)
        if not m:
            sys.exit(f"No <Centre> in {f.name}")
        texts.append(t)
        centres.append((float(m.group(1)), float(m.group(2))))
    ns = geoid_heights(centres, grid)

    tmp = proj / f"Ori-{out_name}.tmp"
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir()
    for f in src.iterdir():
        if f.is_file() and not f.name.startswith("Orientation-") and not SKIP.match(f.name):
            shutil.copy2(f, tmp / f.name)

    for f, t, n in zip(oris, texts, ns):
        t = shift_z(t, "Centre", n)
        t = shift_z(t, "Ter", n)
        t = re.sub(rf"(<AltiSol>)\s*({NUM})\s*(</AltiSol>)",
                   lambda m: f"{m.group(1)}{fmt(float(m.group(2)) - n)}{m.group(3)}", t)
        t = t.replace(f"<FileInterne>Ori-{a.ori}/", f"<FileInterne>Ori-{out_name}/")
        (tmp / f.name).write_text(t)

    tmp.rename(dst)
    print(f"{len(oris)} orientations -> {dst}")
    print(f"geoid height N: min {min(ns):.3f}  max {max(ns):.3f}  "
          f"mean {sum(ns) / len(ns):.3f} m (subtracted from Z)")


if __name__ == "__main__":
    main()
