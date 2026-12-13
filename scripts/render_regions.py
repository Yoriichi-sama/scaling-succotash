#!/usr/bin/env python3
"""Compose independent comparison candidates or project actual swatches onto explicit planar surfaces."""
import argparse
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from studio.regional_render import render
p=argparse.ArgumentParser(description=__doc__)
p.add_argument('--base',required=True,type=Path)
p.add_argument('--map',required=True,type=Path)
p.add_argument('--mode',choices=['candidate','projection'],default='candidate')
for family in ('wood','acp','marble'): p.add_argument('--'+family,type=Path)
p.add_argument('--out',required=True,type=Path)
if __name__=='__main__':
    a=p.parse_args()
    print(render(a.base,a.map,{f:getattr(a,f) for f in ('wood','acp','marble') if getattr(a,f)},a.out,a.mode))
