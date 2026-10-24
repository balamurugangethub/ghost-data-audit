"""Ablation study: re-run the sample audit with one reasoning component disabled at a time."""
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from main import load, score  # noqa: E402

REPO = os.path.dirname(os.path.dirname(HERE))
GOLD = os.path.join(REPO, 'dataset', 'sample_output.csv')
COMPONENTS = ['', 'batch', 'episode', 'coverage', 'workflow_signal', 'audit_filter']

rows = []
for comp in COMPONENTS:
    out = os.path.join(HERE, f'_ablation_{comp or "full"}.csv')
    env = dict(os.environ, GHOST_DISABLE=comp, PYTHONIOENCODING='utf-8')
    subprocess.run([sys.executable, os.path.join(REPO, 'src', 'main.py'), '--requests', 'sample', '--no-llm', '--out', out],
                   env=env, check=True, capture_output=True)
    m = score(load(out), load(GOLD))
    os.remove(out)
    rows.append((comp or '(full system)', m))
print('| configuration | status acc | step P | step R | step F1 | sequence acc |')
print('|---|---|---|---|---|---|')
for name, m in rows:
    print(f"| {name if name.startswith('(') else 'without ' + name} | {m['status_accuracy']:.3f} | {m['step_precision']:.3f} | "
          f"{m['step_recall']:.3f} | {m['step_f1']:.3f} | {m['sequence_accuracy']:.3f} |")
