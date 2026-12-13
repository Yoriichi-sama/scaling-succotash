"""An optional, content-bound Wan job for one completed material result."""
import re
from .material_review import valid_outputs, read_record
from .storage import digest

def select(root, option, sha):
    if type(option) is not int or option not in (1, 2) or not isinstance(sha, str) or not re.fullmatch("[0-9a-f]{64}", sha):
        raise ValueError("Choose a finished design from the current pair.")
    cfg = read_record(root / "project.json")
    if (cfg.get("generation_mode") != "v22-complete-elevation" or cfg.get("blocked_designs")
            or not all(valid_outputs(root, cfg, i) for i in (1, 2))):
        raise ValueError("Finish both material results before starting a video.")
    source = root / f"final_option_{option}.png"
    if digest(source) != sha:
        raise ValueError("The selected result changed. Refresh and choose the current image.")
    folder = root / "videos" / f"{option}-{sha}"
    if folder.parent.is_symlink() or folder.is_symlink():
        raise ValueError("Invalid video workspace.")
    return source, folder

def published(root, option, sha):
    from .wan_pod import verified_video
    source, folder = select(root, option, sha)
    movie = folder / "showcase_combined.mp4"
    if movie.is_symlink() or not verified_video(folder, source):
        raise FileNotFoundError("Video is unavailable for this result.")
    return movie

def available(root, hashes):
    if not (root / "videos").is_dir():
        return {}
    videos = {}
    for key, sha in hashes.items():
        try:
            published(root, int(key), sha)
        except (OSError, ValueError):
            continue
        videos[key] = {"source_sha256": sha, "url": f"files/{root.name}/video/{key}/{sha}.mp4"}
    return videos

def generate(manager, root, job, progress):
    from .wan_pod import generate as render, atomic_copy
    args = (root, job["option"], job["source_sha256"])
    source, folder = select(*args)
    folder.mkdir(parents=True, exist_ok=True)
    # Freeze the chosen bytes before any downloads or GPU work.
    saved = folder / "selected.png"
    atomic_copy(source, saved)
    if digest(saved) != job["source_sha256"]:
        raise ValueError("The selected image changed. Please choose it again.")
    progress("Preparing Wan 2.2 and checking the video models")
    manager.prepare_video()
    backend = manager.backend_factory()
    backend.release_after_job()
    select(*args)
    render(backend, saved, folder, retry_failed=job.get("retry", False), progress=progress)
    published(*args)
