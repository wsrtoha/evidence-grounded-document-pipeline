"""Test driver: run prepare with an injected pause at one adapter call, then wait to be killed.

The pause is test code using the internal injection API; the shipped CLI has no such option.
"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from evidence_pipeline import pipeline  # noqa: E402

ws, case, step, index = sys.argv[1], sys.argv[2], sys.argv[3], int(sys.argv[4])


def wrapper(s, i, real):
    if s == step and i == index:
        sys.stdout.write("READY\n")
        sys.stdout.flush()
        time.sleep(30)
    return real()


pipeline.prepare(ws, case, hooks=pipeline.Hooks(adapter_wrapper=wrapper))
sys.stdout.write("NOT_KILLED\n")
