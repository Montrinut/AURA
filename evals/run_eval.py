"""Compare AURA routing strategies with an offline fixture replay."""

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DATASET = ROOT / "evals" / "datasets" / "routing_benchmark.jsonl"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=DEFAULT_DATASET)
    parser.add_argument(
        "--repeat", type=int, choices=range(1, 21), default=1, metavar="1..20"
    )
    parser.add_argument(
        "--output", type=Path, help="Write JSON to a new file instead of stdout."
    )
    args = parser.parse_args()

    sys.path.insert(0, str(ROOT / "backend"))
    from fixture_eval import evaluate

    try:
        report = evaluate(args.dataset, args.repeat, ROOT)
        encoded = json.dumps(report, indent=2, ensure_ascii=True) + "\n"
        if args.output is None:
            sys.stdout.write(encoded)
        else:
            with args.output.open("x", encoding="utf-8") as output:
                output.write(encoded)
    except (OSError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
