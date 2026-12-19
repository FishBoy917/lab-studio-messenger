#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selfcheck_qm_duplicates.py — QM 허점 차단 기준 자체 점검 (2026-12-20)

- 장면 중복 해시 차단(duplicate_scene_images)
- custom 검증
- 세로 크롭 pad 정책
- QM 문구
- QM 원본 첨부
"""
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from PIL import Image, ImageDraw
import mw_a1_images as I
import mw_a1_producer as P

def test_dhash():
    with tempfile.TemporaryDirectory() as tmpdir:
        # Create 3 identical images
        img1 = Path(tmpdir) / "img1.jpg"
        img2 = Path(tmpdir) / "img2.jpg" 
        img3 = Path(tmpdir) / "img3.jpg"
        
        im = Image.new("RGB", (100, 100), (255, 0, 0))
        im.save(img1, "JPEG")
        im.save(img2, "JPEG") 
        im.save(img3, "JPEG")
        
        # Test identical images
        dups = I.check_scene_duplicates([
            {"path": str(img1)},
            {"path": str(img2)},
            {"path": str(img3)}
        ])
        assert len(dups) >= 2, f"Expected ≥2 duplicates, got {len(dups)}"

        # Test different images
        im2 = Image.new("RGB", (100, 100), (0, 255, 0))
        img4 = Path(tmpdir) / "img4.jpg"
        im2.save(img4, "JPEG")
        
        dups = I.check_scene_duplicates([
            {"path": str(img1)},
            {"path": str(img4)}
        ])
        assert len(dups) == 0, f"Expected 0 duplicates, got {len(dups)}"

        # Test reuse_zoom_ok
        dups = I.check_scene_duplicates([
            {"path": str(img1)},
            {"path": str(img1)},
        ], reuse_zoom_ok=True)
        assert len(dups) == 0, f"Expected 0 duplicates with reuse_zoom_ok, got {len(dups)}"

def test_to_vertical():
    im = Image.new("RGB", (1600, 900), (255, 0, 0))
    out = I._to_vertical(im)
    assert out.size == (1080, 1920), f"Expected (1080,1920), got {out.size}"

def test_verify_custom():
    with tempfile.TemporaryDirectory() as tmpdir:
        img = Path(tmpdir) / "test.jpg"
        im = Image.new("RGB", (100, 100), (255, 0, 0))
        im.save(img, "JPEG")
        
        rec = {"path": str(img), "match": "custom_ok", "custom": True}
        I.verify_scene_images({}, [rec])
        assert rec["match"] == "custom_ok", f"Expected custom_ok, got {rec['match']}"

def test_prompt_text():
    assert "화면 가장자리에서 잘렸거나" in P.AUDIT_PROMPT
    assert "같은 화면이 반복되면" in P.AUDIT_PROMPT
    assert hasattr(P, "_scene_still_b64")

if __name__ == "__main__":
    tests = [
        test_dhash,
        test_to_vertical,
        test_verify_custom,
        test_prompt_text
    ]
    
    failures = []
    for test in tests:
        try:
            test()
        except AssertionError as e:
            failures.append(f"{test.__name__}: {str(e)}")
    
    if failures:
        print("FAIL")
        for f in failures:
            print(" -", f)
        sys.exit(1)
    
    print("SELFCHECK OK 4/4")
    sys.exit(0)
