"""
`unitotem-telemetry`: prints what the node would report. Read-only; the choice is made in the web UI.

  --show     the exact text of the next report (nothing is sent)
  --status   shared, not shared, or undecided
"""
from __future__ import annotations

import argparse
import sys
from typing import Optional


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog='unitotem-telemetry', description=__doc__.splitlines()[1])
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--show', action='store_true', help='print the next report')
    group.add_argument('--status', action='store_true', help='print the choice')
    args = parser.parse_args(argv)

    sys.argv = sys.argv[:1]            # the settings module parses the command line of the manager: not ours
    from utils.models.telemetry import telemetry_settings
    from utils.telemetry import schema
    from utils.telemetry.service import Telemetry

    if args.status:
        choice = telemetry_settings.choice
        print('undecided' if choice is None else 'shared' if choice else 'not shared')
        return 0
    try:
        print(schema.dumps(Telemetry(telemetry_settings, lambda: '').payload()).decode('ascii'))
    except ValueError as exc:
        print(f'unitotem-telemetry: {exc}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
