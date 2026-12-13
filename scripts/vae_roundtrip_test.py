#!/usr/bin/env python3
"""VAE-only round-trip diagnostic to measure texture/color loss before diffusion.

Usage on RunPod:
    python scripts/vae_roundtrip_test.py products/textures/wood/BC_ALW-5050.jpg --dims 512 768 1536
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
from pathlib import Path

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from studio.comfy import ComfyClient
from studio.images import normalize
from studio.storage import atomic_json, gpu_lock
from studio.workflows import vae_roundtrip_graph


def compute_psnr(a: np.ndarray, b: np.ndarray) -> float:
    mse = float(np.mean((a.astype(np.float64) - b.astype(np.float64)) ** 2))
    if mse <= 1e-12:
        return 99.0
    return round(10.0 * math.log10((255.0 ** 2) / mse), 3)


def compute_ssim(a: np.ndarray, b: np.ndarray) -> float:
    from scipy.ndimage import gaussian_filter
    if a.shape != b.shape:
        raise ValueError("VAE roundtrip changed image dimensions")
    ya = np.dot(a.astype(np.float64), [0.299, 0.587, 0.114])
    yb = np.dot(b.astype(np.float64), [0.299, 0.587, 0.114])
    blur = lambda x: gaussian_filter(x, sigma=1.5, truncate=3.5)
    ma, mb = blur(ya), blur(yb)
    va, vb = np.maximum(0, blur(ya*ya)-ma*ma), np.maximum(0, blur(yb*yb)-mb*mb)
    cov = blur(ya*yb)-ma*mb
    c1, c2 = (0.01*255)**2, (0.03*255)**2
    return round(float(np.mean((2*ma*mb+c1)*(2*cov+c2)/((ma*ma+mb*mb+c1)*(va+vb+c2)))), 4)


def compute_high_freq_retention(a: np.ndarray, b: np.ndarray) -> float:
    ga = np.mean(a.astype(np.float64), axis=2)
    gb = np.mean(b.astype(np.float64), axis=2)
    fa = np.abs(np.fft.fftshift(np.fft.fft2(ga)))
    fb = np.abs(np.fft.fftshift(np.fft.fft2(gb)))
    h, w = ga.shape
    cy, cx = h // 2, w // 2
    r = min(h, w) // 8
    yy, xx = np.ogrid[:h, :w]
    hi = ((yy - cy) ** 2 + (xx - cx) ** 2) >= r ** 2
    ea = float(np.sum(fa[hi] ** 2))
    eb = float(np.sum(fb[hi] ** 2))
    return round(eb / max(ea, 1e-12), 4)


def compute_mean_lab_delta(a: np.ndarray, b: np.ndarray) -> float:
    # Explicit RGB distance; no mislabeled CIEDE2000 or encoded-Lab approximation.
    return round(float(np.mean(np.linalg.norm(a.astype(np.float64)-b.astype(np.float64), axis=2))), 3)


def run_vae_roundtrip(swatch_path: Path, out_dir: Path, dims: list[int]) -> dict:
    swatch_path = swatch_path.resolve()
    out_dir = out_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    data_dir = Path(os.getenv("DATA_DIR", "/workspace/elevation-data")).resolve()
    backend = ComfyClient(os.getenv("COMFYUI_URL", "http://127.0.0.1:8188"), 1800, data_dir)

    results = []
    with gpu_lock(data_dir):
        for dim in dims:
            os.environ["STUDIO_MATERIAL_REF_MAX_DIM"] = str(dim)
            inp = out_dir / f"input_dim{dim}.png"
            out = out_dir / f"decoded_dim{dim}.png"
            state = out_dir / f"state_dim{dim}.json"
            normalize(swatch_path, inp, material=True)
            uploaded = backend.upload(inp)
            graph = vae_roundtrip_graph(uploaded, f"studio/vae_roundtrip/{swatch_path.stem}_dim{dim}")
            backend.execute(graph, out, state, retry_failed=True)

            arr_a = np.asarray(Image.open(inp).convert("RGB"))
            arr_b = np.asarray(Image.open(out).convert("RGB"))
            if arr_a.shape != arr_b.shape:
                raise ValueError(f"VAE roundtrip shape mismatch: {arr_a.shape} vs {arr_b.shape}")
            entry = {
                "dim": dim,
                "shape": list(arr_a.shape),
                "psnr_db": compute_psnr(arr_a, arr_b),
                "ssim": compute_ssim(arr_a, arr_b),
                "mean_rgb_l2_distance": compute_mean_lab_delta(arr_a, arr_b),
                "high_freq_energy_ratio": compute_high_freq_retention(arr_a, arr_b),
                "high_freq_note": "Energy ratio can include reconstruction noise; not exact detail retention",
                "input_path": str(inp),
                "decoded_path": str(out),
            }
            results.append(entry)
            print(json.dumps(entry), flush=True)

    report = {"swatch": str(swatch_path), "results": results}
    atomic_json(out_dir / "vae_roundtrip_report.json", report)
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("swatch", type=Path, help="Path to a material swatch image")
    parser.add_argument("--output", type=Path, default=Path("vae_roundtrip_out"), help="Output folder")
    parser.add_argument("--dims", type=int, nargs="+", default=[512, 768, 1536], help="Resolutions to test")
    args = parser.parse_args()
    run_vae_roundtrip(args.swatch, args.output, args.dims)


if __name__ == "__main__":
    main()
