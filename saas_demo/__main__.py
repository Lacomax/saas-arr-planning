"""python -m saas_demo [--seed 42]: generate the exports, compute everything, write reports/."""
from __future__ import annotations

import argparse
import sys

from . import data, metrics, report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    data.generate(data.ROOT / "data", args.seed)
    result = report.collect(metrics.connect())
    report.export(result)
    allowed = report.facts(result)
    for name, value in allowed.items():
        print(f"{name:40} {value}")
    text = (data.ROOT / "reports/commentary.md")
    if text.exists():
        unknown = report.check_commentary(text.read_text(encoding="utf-8"), allowed)
        if unknown:
            print("Commentary: figures that are not in facts.json:", ", ".join(unknown))
            return 1
        print("Commentary: every figure is in facts.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
