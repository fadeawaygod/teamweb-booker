"""Keep interactive console results visible until the user dismisses them."""
from __future__ import annotations

import sys
import traceback
from typing import Sequence

from .cli import main


def wait_for_exit() -> None:
    """Wait for one Windows key, or Enter on other platforms."""
    try:
        if sys.platform == "win32":
            import msvcrt

            print("\n按任意鍵離開…", end="", flush=True)
            # Discard earlier input so the user can read the final result.
            while msvcrt.kbhit():
                msvcrt.getwch()
            msvcrt.getwch()
        else:
            input("\n按 Enter 離開…")
    except (KeyboardInterrupt, EOFError):
        pass


def run(argv: Sequence[str] | None = None) -> int:
    """Run the CLI and pause only for interactive terminal sessions."""
    arguments = list(sys.argv[1:] if argv is None else argv)
    interactive = not arguments and sys.stdin.isatty()
    try:
        return main(arguments)
    except Exception:
        if not interactive:
            raise
        traceback.print_exc()
        return 1
    finally:
        if interactive:
            wait_for_exit()
