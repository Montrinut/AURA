"""Manual Windows desktop helper entry point."""

import argparse
import json
import sys
from collections.abc import Sequence

from desktop_helper import ipc, uia


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument(
        "--start", action="store_true", help="Start in this foreground console."
    )
    action.add_argument(
        "--status", action="store_true", help="Query the current Windows logon."
    )
    action.add_argument(
        "--inspect", choices=uia.VIEWS, help="Read one enabled UI Automation view."
    )
    parser.add_argument(
        "--enable-uia",
        action="store_true",
        help="Allow UIA reads for this foreground run.",
    )
    args = parser.parse_args(argv)
    if args.enable_uia and not args.start:
        parser.error("--enable-uia requires --start.")
    active = False

    def show_active() -> None:
        nonlocal active
        active = True
        print("AURA Desktop Helper ACTIVE. Press Ctrl+C to stop.", flush=True)
        if args.enable_uia:
            print(
                "On-demand UI Automation reads are enabled for this logon.", flush=True
            )

    try:
        if args.status:
            if ipc.query_status():
                print("AURA Desktop Helper is active.")
                return 0
            print("AURA Desktop Helper is inactive.")
            return 1
        if args.inspect is not None:
            result = ipc.query_uia(args.inspect)
            print(json.dumps(result, ensure_ascii=True))
            return 1 if "error" in result else 0
        if not (
            sys.stdin.isatty() and sys.stdout.isatty() and ipc.in_interactive_session()
        ):
            parser.error(
                "Start the helper manually in the owner's interactive Windows console."
            )
        ipc.serve_status(show_active, enable_uia=args.enable_uia)
    except ipc.DesktopIpcError as error:
        print(str(error), file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 0
    finally:
        if active:
            print("AURA Desktop Helper stopped.", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
