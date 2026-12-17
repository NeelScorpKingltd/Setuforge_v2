#!/usr/bin/env python3
"""Fetch pinned upstream reference files to a separate local directory.

Downloads only; does not execute upstream code. Consult the upstream owner's
reuse permissions before copying their material into your own distribution.
"""
import argparse
import hashlib
import json
from pathlib import Path
import urllib.request

if __name__=='__main__':
    root=Path(__file__).resolve().parents[1]
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--output',type=Path,default=root/'runtime/upstream_reference')
    a=p.parse_args()
    manifest=json.loads((root/'data/upstream_reference_manifest.json').read_text())
    for item in manifest['files']:
        dest=a.output/item['path']
        if dest.exists():
            if hashlib.sha256(dest.read_bytes()).hexdigest()==item['sha256']:
                print('Already verified:',item['path']);continue
            raise FileExistsError('Existing file differs; choose a fresh output directory.')
        url=f"https://raw.githubusercontent.com/akarshrajsingh7/supplychain-copilot/{manifest['commit']}/{item['path']}"
        with urllib.request.urlopen(urllib.request.Request(url,headers={'User-Agent':'SetuForge-reference-reader'}),timeout=30) as r:
            content=r.read()
        if hashlib.sha256(content).hexdigest()!=item['sha256']:
            raise ValueError('Upstream file hash does not match the inspected revision.')
        dest.parent.mkdir(parents=True,exist_ok=True);dest.write_bytes(content)
        print('Downloaded and verified:',item['path'])
