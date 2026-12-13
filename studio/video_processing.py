"""One WAN clip, then real frame reversal. Atomic outputs and hash-based resume."""
import json
import subprocess
from fractions import Fraction
from functools import lru_cache
from pathlib import Path
from .storage import atomic_json, digest


@lru_cache(maxsize=1)
def _has_fps_mode():
    help_result = subprocess.run(['ffmpeg', '-hide_banner', '-h', 'full'],
                                 capture_output=True, text=True, check=True, timeout=120)
    return any(line.lstrip().startswith(('-fps_mode ', '-fps_mode['))
               for line in (help_result.stdout + help_result.stderr).splitlines())


def fps_sync_args(mode):
    """Support old Ubuntu FFmpeg and newer builds that removed -vsync."""
    legacy = {'cfr': '1', 'passthrough': '0'}
    if mode not in legacy:
        raise ValueError('Unsupported frame synchronization mode')
    return ['-fps_mode', mode] if _has_fps_mode() else ['-vsync', legacy[mode]]


def probe(path):
    result = subprocess.run(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-count_frames',
                             '-show_entries', 'stream=width,height,avg_frame_rate,nb_read_frames,duration,codec_name,pix_fmt:format=duration',
                             '-of', 'json', str(path)], capture_output=True, text=True, check=True, timeout=120)
    data = json.loads(result.stdout)
    stream = data['streams'][0]
    return {'codec': stream.get('codec_name'), 'pixel_format': stream.get('pix_fmt'), 'width': int(stream['width']), 'height': int(stream['height']),
            'fps': float(Fraction(stream['avg_frame_rate'])), 'frames': int(stream['nb_read_frames']),
            'duration': float(stream.get('duration') or data['format']['duration'])}


def validate(info, frames, fps, size=None, *, delivery=True):
    if info['frames'] != frames or abs(info['fps'] - fps) > .01 or abs(info['duration'] - frames/fps) > .15:
        raise RuntimeError('Unexpected video duration, frame count or playback speed')
    if delivery and (info.get('codec') not in (None, 'h264') or info.get('pixel_format') not in (None, 'yuv420p')):
        raise RuntimeError('Expected H.264 YUV420p showcase video')
    if size and (info['width'], info['height']) != tuple(size):
        raise RuntimeError('Video dimensions changed')


