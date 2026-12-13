"""Build missing selector WebPs offline. Never overwrite a supplied image."""
import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from studio.storage import load_active_catalog
from studio.swatch_gallery import gallery, preview, FOLDERS


def build(root):
    root = Path(root).resolve()
    cat = load_active_catalog(root)
    choices, index = gallery(root,cat)
    made = skipped = 0
    for family,items in choices.items():
        for item in items:
            key = item["previews"][0].split("/")[-1].split(".")[0]
            first,source = index[key]
            if first != source:
                skipped += 1
                continue
            stem = Path(source[0]).stem
            folder = root/"products"/"webp"/FOLDERS[family][0]
            if not folder.resolve().is_relative_to(root):
                raise ValueError("Preview directory must be inside the project")
            folder.mkdir(parents=True,exist_ok=True)
            data = preview(root,index,key)
            with (folder/(stem+".webp")).open("xb") as f:
                f.write(data)
            made+=1
    return made, skipped


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root",type=Path,default=ROOT,help="Directory containing products/")
    counts=build(parser.parse_args().root)
    print("Created %d previews. Kept %d existing previews." % counts)
