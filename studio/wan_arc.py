"""Two physical camera briefs and deterministic FFmpeg arc assembly.

The renderer creates:
    Center -> Left -> Center -> Right -> Center

Each outward WAN clip (center -> left and center -> right) is resampled to
exact LEG_FRAMES frames at FPS. Each return reverses its corresponding outward
clip with FFmpeg and concatenates all four legs with duplicate boundary frames
removed.
"""

import subprocess
from pathlib import Path

from .video_processing import probe, validate, fps_sync_args
from .wan_quality import assess_camera_motion, opening_and_seam


REVISION = "left-center-right-center-v6"

# Delivery frame rate and per-leg length (4.0 s per leg at 24 FPS).
# Full loop (Center -> Left -> Center -> Right -> Center) = 381 frames (~15.88 s).
FPS = 24
LEG_FRAMES = 96
LOOP_FRAMES = 4 * (LEG_FRAMES - 1) + 1

# Kept free of camera/orbit motion tokens (e.g. "large orbit", "full circle",
# "camera roll", "digital zoom") that can dampen camera movement in WAN 2.2.
NEGATIVE = (
    "static frame, frozen image, still photo, no camera movement, "
    "shaky handheld camera, jitter, abrupt cut, flash, "
    "building warping, bending walls, melting facade, morphing windows, "
    "changing floor count, distorted architecture, flickering textures, "
    "blurry, out of focus, low quality, overexposed, "
    "text, watermark, subtitles"
)


def camera_prompt(direction):
    """Generate one outward camera-motion brief (center -> left or center -> right)."""
    if direction not in ("left", "right"):
        raise ValueError("Camera direction must be left or right")

    opposite = "right" if direction == "left" else "left"

    return (
        "Smooth cinematic architectural drone dolly shot starting from the "
        "exact input view of the building. "
        f"The camera glides steadily to the {direction} along a gentle curved "
        "arc across the front facade while rising slightly and smoothly "
        f"panning {opposite} to keep the entire building centered in frame. "
        "Clear, natural 3D perspective shift and depth parallax across "
        "existing facade edges and recesses as the "
        "viewing angle smoothly opens up. "
        "Preserve the source time of day, exposure, light direction and illuminated fixtures. Crisp architectural details, solid "
        "building structure, level horizon, fluid continuous motion from "
        "start to finish. Preserve the exact facade materials, floors, windows, "
        "doors, roofline and structural edges. Avoid revealing unseen sides or "
        "changing the building. Keep all environmental motion minimal."
    )


def render_arcs(left, right, destination):
    """Render Center -> Left -> Center -> Right -> Center at exact FPS.

    Frame layout (at FPS=24, LEG_FRAMES=96):
        Center -> Left  : 96 frames (4.00 s)
        Left -> Center  : 95 frames (reversed left, duplicate endpoint dropped)
        Center -> Right : 95 frames (duplicate center start frame dropped)
        Right -> Center : 95 frames (reversed right, duplicate endpoint dropped)

    Total: 381 frames = 15.875 seconds at 24 FPS.
    """
    left = Path(left)
    right = Path(right)
    destination = Path(destination)

    infos = [
        probe(left),
        probe(right),
    ]

    size = (
        infos[0]["width"],
        infos[0]["height"],
    )

    for info in infos:
        if info["frames"] < 16:
            raise ValueError(
                "Both camera arcs must contain at least 16 frames"
            )
        if (info["width"], info["height"]) != size:
            raise ValueError(
                "Both camera arcs must have matching dimensions"
            )

    destination.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    filters = []

    for index, info in enumerate(infos):
        source_frames = info["frames"]

        # Map original source timestamps onto the 4-second outward-leg timeline
        # and interpolate smoothly to target delivery FPS.
        filters.append(
            f"[{index}:v]"
            f"settb=AVTB,"
            f"setpts=N*{LEG_FRAMES - 1}/"
            f"(({source_frames - 1})*{FPS}*TB),"
            f"tpad=stop_mode=clone:stop=4,"
            f"minterpolate=fps={FPS}:mi_mode=mci,"
            f"tpad=stop_mode=clone:stop=16,"
            f"trim=end_frame={LEG_FRAMES},"
            f"setpts=N/({FPS}*TB),"
            f"split[f{index}][r{index}]"
        )

        # Reverse the outward leg for a deterministic return to center,
        # dropping the duplicate endpoint frame.
        filters.append(
            f"[r{index}]"
            f"reverse,"
            f"trim=start_frame=1,"
            f"setpts=N/({FPS}*TB)"
            f"[b{index}]"
        )

    # Drop the duplicate center frame at the start of the right outward clip
    # The caller screens center-frame similarity; equality is not assumed.
    filters.append(
        f"[f1]"
        f"trim=start_frame=1,"
        f"setpts=N/({FPS}*TB)"
        f"[rightout]"
    )

    # Final playback order:
    #   1. Center -> Left  ([f0])
    #   2. Left   -> Center ([b0])
    #   3. Center -> Right ([rightout])
    #   4. Right  -> Center ([b1])
    filters.append(
        "[f0][b0][rightout][b1]"
        "concat=n=4:v=1:a=0[out]"
    )

    temporary = destination.with_suffix(".part.mp4")

    command = [
        "ffmpeg",
        "-hide_banner",
        "-loglevel", "error",
        "-nostdin", "-filter_complex_threads", "2",
        "-y",
        "-i", str(left),
        "-i", str(right),
        "-filter_complex", ";".join(filters),
        "-map", "[out]",
        "-an",
        "-c:v", "libx264",
        "-crf", "17",
        "-pix_fmt", "yuv420p",
        "-r", str(FPS),
        *fps_sync_args("cfr"),
        "-movflags", "+faststart",
        str(temporary),
    ]

    try:
        subprocess.run(command, check=True, timeout=600)

        result = probe(temporary)
        validate(result, LOOP_FRAMES, FPS, size)

        temporary.replace(destination)

        return {
            **result,
            "processing_revision": REVISION,
            "requested_path": [
                "center",
                "left",
                "center",
                "right",
                "center",
            ],
        }
    finally:
        temporary.unlink(missing_ok=True)
