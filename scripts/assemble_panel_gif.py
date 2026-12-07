#!/usr/bin/env python3
"""Assemble lossless-size UI captures with a shared palette and readable holds."""
import json
import os
from pathlib import Path
from PIL import Image

root = Path(os.environ.get("PANEL_TOUR_DIR", "dist/panel-tour"))
manifest = json.loads((root / "manifest.json").read_text())
scenes = manifest["scenes"]
images = [Image.open(root / scene["file"]).convert("RGB") for scene in scenes]
width, height = images[0].size
assert all(image.size == (width, height) for image in images)
# A single palette keeps the static shell stable between frames. No resizing,
# lossy video intermediate, fades or blur are applied to the text.
atlas = Image.new("RGB", (width, height * len(images)), "white")
for index, image in enumerate(images):
    atlas.paste(image, (0, index * height))
palette = atlas.quantize(colors=256, method=Image.Quantize.MEDIANCUT)
frames = [image.quantize(palette=palette, dither=Image.Dither.NONE) for image in images]
frames[0].save(root / "panel.gif", save_all=True, append_images=frames[1:],
               duration=[scene["duration"] for scene in scenes], loop=0,
               optimize=True, disposal=1)
with Image.open(root / "panel.gif") as gif:
    assert gif.n_frames == len(scenes) and gif.size == (width, height)
print(f"panel.gif: {width} x {height}, {len(scenes)} frames, "
      f"{sum(scene['duration'] for scene in scenes) / 1000:g} seconds, "
      f"{(root / 'panel.gif').stat().st_size:,} bytes")
