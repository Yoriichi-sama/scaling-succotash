#!/usr/bin/env python3
"""Activate the direct pipeline for new projects/rounds; preserve all saved outputs."""
import argparse
from pathlib import Path
from enable_performance import enable

if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--design-steps',type=int,default=70)
    args=parser.parse_args()
    enable(Path(__file__).resolve().parents[1],args.design_steps,direct=True)
    print('Direct pipeline enabled: BF16 cleanup 25; BF16 designs; BF16 all-material pass 45.')
    print('No automated visual reviews or automatic reports. Designs A and B run independently, one at a time; materials are applied separately.')
    print('Restart both services, then upload a new image or Generate 2 new designs. Resume preserves old workflows.')
