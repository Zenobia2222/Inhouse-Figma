from pathlib import Path
import numpy as np
from PIL import Image
from app.matching.layered_assets import template, _stronger_face


def test_replace_wrong_variant_only_on_distinctive_composite():
    root = Path(__file__).parents[1] / "app/preset_assets/clinical"
    imgs = {p.stem: Image.open(p).convert("RGBA") for p in root.glob("protocol*.png")}
    choices = {k: template(v) for k, v in imgs.items()}
    cool, warm = "protocol_done", "protocol_done_qc_error"
    for k, other in [(cool, warm), (warm, cool)]:
        tile = imgs[k].resize((240, round(240 * imgs[k].height / imgs[k].width)))
        scene = Image.new("RGB", (610, 360), (21, 32, 40))
        scene.paste(tile, (181, 290 - tile.height), tile)
        ref = np.asarray(scene)
        face = [181, 146, 240, 144]
        assert _stronger_face(ref, face, choices, k, other)
        assert not _stronger_face(ref, face, choices, other, k)
        assert not _stronger_face(ref, face, choices, k, None)
        assert not _stronger_face(ref, face, choices, k, "protocol_pending")
        assert not _stronger_face(ref, face, {**choices, "copy": choices[k]}, k, "copy")
