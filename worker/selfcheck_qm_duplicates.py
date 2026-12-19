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
        tmpdir = Path(tmpdir)
        
        # Create distinct test images
        img1 = tmpdir / "diagonal.jpg"
        img2 = tmpdir / "circle.jpg"
        
        # Image 1: Diagonal stripes
        im1 = Image.new("RGB", (200, 200), (255, 255, 255))
        draw = ImageDraw.Draw(im1)
        for i in range(0, 200, 10):
            draw.line((i, 0, 0, i), fill=(255, 0, 0), width=5)
        im1.save(img1, "JPEG")
        
        # Image 2: Circle with opposite stripes
        im2 = Image.new("RGB", (200, 200), (255, 255, 255)) 
        draw = ImageDraw.Draw(im2)
        draw.ellipse((50, 50, 150, 150), fill=(0, 255, 0))
        for i in range(0, 200, 10):
            draw.line((0, i, i, 0), fill=(0, 0, 255), width=5)
        im2.save(img2, "JPEG")
        
        # Verify hashes are different
        h1 = I._dhash(im1)
        h2 = I._dhash(im2)
        assert I._hamming(h1, h2) >= 6, f"Expected hamming ≥6, got {I._hamming(h1, h2)}"
        
        # Test identical images
        dups = I.check_scene_duplicates([
            {"path": str(img1)},
            {"path": str(img1)},
        ])
        assert len(dups) == 1, f"Expected 1 duplicate, got {len(dups)}"
        
        # Test different images
        dups = I.check_scene_duplicates([
            {"path": str(img1)},
            {"path": str(img2)},
        ])
        assert len(dups) == 0, f"Expected 0 duplicates, got {len(dups)}"

        # Create distinct test images for zoom variants
        im3 = Image.new("RGB", (300, 300), (255, 255, 255))
        draw = ImageDraw.Draw(im3)
        # Left top black rectangle
        draw.rectangle((0, 0, 150, 150), fill=(0, 0, 0))
        # Right bottom blue circle
        draw.ellipse((180, 180, 280, 280), fill=(0, 0, 255))
        img_base = tmpdir / "base.jpg"
        im3.save(img_base, "JPEG")
        
        # Test reuse_zoom_ok with different crops
        center = I._crop_variant(im3, "center")
        periphery = I._crop_variant(im3, "periphery")
        img_center = tmpdir / "center.jpg"
        img_periphery = tmpdir / "periphery.jpg"
        center.save(img_center, "JPEG")
        periphery.save(img_periphery, "JPEG")
        
        # Calculate hashes from saved files to match real usage
        h_center = I._dhash(str(img_center))
        h_periphery = I._dhash(str(img_periphery))
        assert I._hamming(h_center, h_periphery) >= 8, f"Expected crop hamming ≥8, got {I._hamming(h_center, h_periphery)}"
        
        dups = I.check_scene_duplicates([
            {"path": str(img_center)},
            {"path": str(img_periphery)},
        ], reuse_zoom_ok=True)
        assert len(dups) == 0, f"Expected 0 duplicates with reuse_zoom_ok, got {len(dups)}"
        
        # Same file should still be caught even with reuse_zoom_ok
        dups = I.check_scene_duplicates([
            {"path": str(img_base)},
            {"path": str(img_base)},
        ], reuse_zoom_ok=True)
        assert len(dups) == 1, f"Expected 1 duplicate with reuse_zoom_ok, got {len(dups)}"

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
