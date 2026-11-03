"""Command-line entry point: ``nem-dashboard <command>``."""

from __future__ import annotations

import argparse
from collections.abc import Sequence

from nem_dashboard import __version__


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="nem-dashboard",
        description="Stream live NEM electricity data over MQTT and visualise it.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    build_parser().parse_args(argv)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
