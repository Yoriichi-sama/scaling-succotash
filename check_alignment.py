"""Check a downloaded Studio pair offline, optionally write one new PNG."""
import argparse
import json
from pathlib import Path
import numpy as np
from PIL import Image, ImageOps
from studio.candidate_checks import native_warnings
from studio.alignment import align_pixels


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base",type=Path,help="Saved base design before material application")
    parser.add_argument("candidate",type=Path,help="Finished candidate for the same design")
    parser.add_argument("--out",type=Path,help="Optional new PNG. Existing files are never overwritten.")
    args=parser.parse_args(argv)
    if args.out and (args.out.suffix.lower()!=".png" or args.out.exists()):
        parser.error("Choose a new PNG path.")
    with Image.open(args.base) as raw, Image.open(args.candidate) as other:
        for im in (raw,other):
            if max(im.size)>8192 or im.width*im.height>20000000:
                parser.error("Use images up to 20 megapixels and 8192 pixels per side.")
        base,result=ImageOps.exif_transpose(raw), ImageOps.exif_transpose(other)
        if base.size != result.size:
            parser.error("Base and candidate must have the same dimensions.")
        report={}
        notes=native_warnings(base,result,"candidate",alignment=report)
        print(json.dumps(dict(warnings=notes,alignment=report),indent=2))
        if args.out:
            if not report.get("exportable"):
                parser.error("No supported framing correction. No file written.")
            output=align_pixels(np.asarray(result.convert("RGB")),report)
            with args.out.open("xb") as stream:
                Image.fromarray(output).save(stream,format="PNG")


if __name__=="__main__":
    main()
