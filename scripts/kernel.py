"""List the kernel primitives or evaluate one graph query on standard input."""

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from kernel import PRIMITIVES, Graph


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("primitives", "query"))
    args = parser.parse_args()
    if args.command == "primitives":
        print(json.dumps(PRIMITIVES, indent=2))
        return 0
    if args.command == "query":
        try:
            body = json.load(sys.stdin)
            graph = Graph(body["snapshot"])
            print(
                json.dumps(
                    {
                        "scope": graph.scope,
                        "revision": graph.revision,
                        "result": graph.query(body["expression"]),
                    },
                    indent=2,
                )
            )
        except (KeyError, TypeError, ValueError) as error:
            parser.error(str(error))
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
