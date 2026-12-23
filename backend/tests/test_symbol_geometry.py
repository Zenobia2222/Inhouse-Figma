import cv2
import numpy as np
from app.rendering.symbol_geometry import controls, ornament


def test_repair_only_when_reference_cross_corroborates_alternate_center():
    gray = np.full((450, 700), 83, np.uint8)
    node = dict(sel="button", cross=[614, 285, 50, 50, 67, 143, 547, 142])
    assert not controls(gray, [node])
    for x, y in [(572, 167), (639, 310)]:
        cv2.line(gray, (x - 10, y - 10), (x + 10, y + 10), 239, 2, cv2.LINE_AA)
        cv2.line(gray, (x + 10, y - 10), (x - 10, y + 10), 239, 2, cv2.LINE_AA)
        rules = controls(gray, [node])
        if x == 572:
            assert abs(int(rules["button"]["left"][:-2]) - 480) <= 2
            assert abs(int(rules["button"]["top"][:-2]) + 1) <= 2
        else:
            assert not rules


def test_symmetric_marker_requires_independent_evidence_and_no_existing_icon():
    ref = np.full((260, 580, 3), 26, np.uint8)
    drawn = ref.copy()
    lines = [["Project", 183, 107, 234, 48, "#ffffff"]]
    pts = np.array(
        [[153, 100], [157, 110], [167, 114], [157, 118], [153, 128], [149, 118], [139, 114], [149, 110]]
    )
    cv2.fillPoly(ref, [pts], (10, 240, 234))
    assert ornament(ref, drawn, lines)
    assert not ornament(ref, ref, lines)
    assert not ornament(ref, drawn, [])
    cv2.rectangle(ref, (139, 100), (167, 128), (10, 240, 234), -1)
    assert not ornament(ref, drawn, lines)


def test_nested_chevron_requires_unique_matching_direction_and_ring():
    gray = np.full((430, 740), 140, np.uint8)
    node = dict(sel="button", chevron=[540, 280, 44, 44, 92, 146, 448, 134], direction=1, circle=True)
    assert not controls(gray, [node])
    cv2.circle(gray, (470, 156), 28, 60, -1, cv2.LINE_AA)
    path = np.array([[464, 144], [476, 156], [464, 168]], dtype=np.int32)
    cv2.polylines(gray, [path], False, 245, 2, cv2.LINE_AA)
    props = controls(gray, [node])["button"]
    assert abs(int(props["width"][:-2]) - 56) <= 2
    assert abs(int(props["left"][:-2]) - 350) <= 2
    assert abs(int(props["top"][:-2]) + 18) <= 2
    assert not controls(gray, [dict(node, direction=-1)])
    cv2.polylines(gray, [path + [92, 0]], False, 245, 2, cv2.LINE_AA)
    assert not controls(gray, [node])
