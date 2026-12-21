"""Launch one trusted argv after the parent releases the private stdin gate."""

import json
import subprocess
import sys


def main() -> int:
    request = sys.stdin.buffer.read()
    if not request:
        return 125
    try:
        argv = json.loads(request)
        with subprocess.Popen(argv, shell=False, stdin=subprocess.DEVNULL) as child:
            code = child.wait()
            # Windows reports unsigned exit codes, but sys.exit takes a signed int.
            return code - 2**32 if code >= 2**31 else code
    except (OSError, ValueError):
        print("The worker executable could not be started.", file=sys.stderr)
        return 126


if __name__ == "__main__":
    sys.exit(main())
