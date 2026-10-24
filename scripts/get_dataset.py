"""Fetch the public challenge dataset into ./dataset (it is not redistributed in this repository).

    python scripts/get_dataset.py
"""
import os
import shutil
import subprocess
import sys
import tempfile

REPO_URL = 'https://github.com/interviewstreet/hackerrank-orchestrate-october26.git'
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEST = os.path.join(ROOT, 'dataset')

if os.path.isdir(DEST):
    sys.exit(f'{DEST} already exists')
with tempfile.TemporaryDirectory() as tmp:
    subprocess.run(['git', 'clone', '--depth', '1', REPO_URL, tmp], check=True)
    shutil.copytree(os.path.join(tmp, 'dataset'), DEST)
print('dataset ready at', DEST)
