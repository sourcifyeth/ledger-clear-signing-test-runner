"""Command line of the runner."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import artifact


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ledger-runner", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)

    run = commands.add_parser("run", help="run one test file")
    run.add_argument("test_file", type=Path)
    run.add_argument("-o", "--output", type=Path, required=True, help="the results.json to write")

    matrix = commands.add_parser("matrix", help="run the test matrix of the registry workflow")
    matrix.add_argument("matrix", help="JSON array with entity, descriptor_name and test_file")
    matrix.add_argument("--registry-root", type=Path, required=True)
    matrix.add_argument("-o", "--output-dir", type=Path, required=True)

    for command in (run, matrix):
        command.add_argument("--screens", type=Path, help="the folder for the PNG files")
        command.add_argument("--model", default="flex", choices=["flex", "stax", "apex_p"])
        command.add_argument("-v", "--verbose", action="store_true")

    artifact.add_commands(commands)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.command in artifact.COMMANDS:
        return artifact.run_command(args)

    if args.command == "run":
        name = args.output.name.removesuffix(".json").removesuffix(".tests")
        jobs = [(args.test_file, args.output, name)]
    else:
        jobs = []
        for entry in json.loads(args.matrix):
            name = f"{entry['entity']}__{entry['descriptor_name']}"
            artifact.check_name(name)
            test_file = args.registry_root / entry["test_file"]
            jobs.append((test_file, args.output_dir / f"{name}.json", name))

    # This import needs the emulator and the converter. The artifact commands do not.
    from .device import Device
    from .runner import run_file, stderr_log, write_json

    failures = 0
    with Device(args.model) as device:
        for test_file, output, name in jobs:
            if args.verbose:
                stderr_log(f"# {name}")
            log = stderr_log if args.verbose else lambda _: None
            screens = args.screens / name if args.screens else None
            try:
                write_json(output, run_file(device, test_file, screens, log))
            except Exception as e:
                # One file that is not valid must not stop the other files.
                failures += 1
                stderr_log(f"{test_file}: {type(e).__name__}: {e}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
