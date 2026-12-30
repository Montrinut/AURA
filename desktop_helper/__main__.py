"""Manual Windows desktop helper entry point."""

import argparse
import json
import os
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from threading import Thread
from time import monotonic, sleep
from typing import cast
from uuid import UUID

from desktop_helper import control, explorer, ipc, uia

_HANDOFF_SECONDS = 5.0


def _window_handle(value: str) -> int:
    try:
        handle = int(value, 0)
    except ValueError:
        raise argparse.ArgumentTypeError(
            "Use a decimal or hexadecimal window handle."
        ) from None
    if not 0 < handle <= 0xFFFFFFFF:
        raise argparse.ArgumentTypeError("Use a valid Windows window handle.")
    return handle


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
    action.add_argument(
        "--control", choices=control.COMMANDS, help="Use the local control channel."
    )
    action.add_argument(
        "--identify-checkbox",
        action="store_true",
        help="Identify a focused checkbox after five seconds.",
    )
    action.add_argument("--explorer", nargs=3, metavar=("VERB", "TASK", "OPERATION"))
    parser.add_argument(
        "--enable-uia",
        action="store_true",
        help="Allow UIA reads for this foreground run.",
    )
    parser.add_argument(
        "--enable-chat-downloads",
        action="store_true",
        help="Allow AURA chat to read controls in the open Downloads window.",
    )
    parser.add_argument("--enable-chat-explorer", action="store_true")
    parser.add_argument(
        "--approve-toggle", type=_window_handle, nargs=2, metavar=("WINDOW", "CHECKBOX")
    )
    parser.add_argument("--allow-checkbox-click-fallback", action="store_true")
    parser.add_argument(
        "--windows-mcp-runtime", type=Path,
        help="Verify the synthetic checkbox with the isolated Windows-MCP Python before handoff.",
    )
    args = parser.parse_args(argv)
    if (args.enable_uia or args.enable_chat_downloads) and not args.start:
        parser.error("--enable-uia and --enable-chat-downloads require --start.")
    if args.approve_toggle and (
        not args.start or args.enable_uia or args.enable_chat_downloads
    ):
        parser.error(
            "--approve-toggle requires a dedicated --start without --enable-uia."
        )
    if args.allow_checkbox_click_fallback and not args.approve_toggle:
        parser.error("--allow-checkbox-click-fallback requires --approve-toggle.")
    if args.windows_mcp_runtime is not None and not args.approve_toggle:
        parser.error("--windows-mcp-runtime requires --approve-toggle.")
    if args.enable_chat_explorer and (
        not args.start or args.approve_toggle or args.enable_uia or args.enable_chat_downloads
    ):
        parser.error("--enable-chat-explorer requires a dedicated --start.")
    active = False
    controller: control.Controller | None = None
    explorer_controller: explorer.ExplorerController | None = None

    def show_active() -> None:
        nonlocal active
        active = True
        print("AURA Desktop Helper ACTIVE. Press Ctrl+C to stop.", flush=True)
        if args.enable_uia:
            print(
                "On-demand UI Automation reads are enabled for this logon.", flush=True
            )
        if args.enable_chat_downloads:
            print("AURA chat can read known Downloads commands.", flush=True)
        if args.enable_chat_explorer:
            print("Approved Downloads actions enabled. Ctrl+C or desktop stop revokes control.", flush=True)

    try:
        if args.explorer is not None:
            verb, raw_id, operation = args.explorer
            if verb not in explorer.VERBS or operation not in explorer.OPERATIONS:
                parser.error("Unknown Explorer operation.")
            try:
                task = UUID(raw_id)
            except ValueError:
                parser.error("Explorer operations require a task ID.")
            print(json.dumps(ipc.query_explorer(verb, task, operation)))
            return 0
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
        if args.control is not None:
            command = cast(control.Command, args.control)
            status = ipc.query_control(command)
            print(json.dumps(status))
            if command == "stop" and (status is None or status["enabled"] is False):
                return 0
            return 0 if status is not None and status["accepted"] is True else 1
        if not (
            sys.stdin.isatty() and sys.stdout.isatty() and ipc.in_interactive_session()
        ):
            parser.error(
                "Start the helper manually in the owner's interactive Windows console."
            )
        if args.identify_checkbox or args.approve_toggle:
            from desktop_helper.windows_control import WindowsControl, focused_handles

            if args.identify_checkbox:
                print("Focus the checkbox within five seconds.", flush=True)
                sleep(_HANDOFF_SECONDS)
                native = WindowsControl(*focused_handles())
                if native.sample() is None:
                    raise control.ControlError(
                        "The checkbox is not available for control."
                    )
                print(
                    json.dumps(
                        {
                            "window": native.target.window,
                            "checkbox": native.target.checkbox,
                        }
                    )
                )
                return 0

            native = WindowsControl(*args.approve_toggle)
            if args.windows_mcp_runtime is not None:
                from asyncio import run

                from desktop_helper.windows_mcp import observe_checkbox

                run(observe_checkbox(args.windows_mcp_runtime, native.target))
                print("Windows-MCP verified the fixture checkbox.", flush=True)
            local = Path(os.environ.get("LOCALAPPDATA", ""))
            if not local.is_absolute():
                raise control.ControlError("The local audit directory is unavailable.")
            controller = control.Controller(
                native.target,
                allow_click=args.allow_checkbox_click_fallback,
                sample=native.sample,
                action=native.execute,
                audit=control.audit_sink(local / "AURA" / "desktop-control.jsonl"),
                launch=lambda run: Thread(target=run, daemon=True).start(),
            )
            _serve_control(controller, show_active)
        elif args.enable_chat_explorer:
            from desktop_helper import windows_explorer

            local = Path(os.environ.get("LOCALAPPDATA", ""))
            if not local.is_absolute():
                raise control.ControlError("The local audit directory is unavailable.")
            explorer_controller = explorer.ExplorerController(
                resolve=windows_explorer.resolve,
                sample=windows_explorer.InputDesktop().sample,
                execute=windows_explorer.execute,
                audit=control.audit_sink(local / "AURA" / "desktop-control.jsonl"),
                launch=lambda run: Thread(target=run, daemon=True).start(),
            )
            ipc.serve_status(
                show_active, operate=explorer_controller.control, explore=explorer_controller.request
            )
        else:
            ipc.serve_status(
                show_active,
                enable_uia=args.enable_uia,
                enable_chat_downloads=args.enable_chat_downloads,
            )
    except (ipc.DesktopIpcError, control.ControlError) as error:
        print(str(error), file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 0
    finally:
        if controller is not None:
            controller.command("stop")
        if explorer_controller is not None:
            explorer_controller.control("stop")
        if active:
            print("AURA Desktop Helper stopped.", flush=True)
    return 0


def _serve_control(
    controller: control.Controller, show_active: Callable[[], None]
) -> None:
    handoff: float | None = None

    def announce() -> None:
        nonlocal handoff
        show_active()
        print(
            "One checkbox toggle approved. Focus the approved checkbox within five seconds.",
            flush=True,
        )
        handoff = monotonic() + _HANDOFF_SECONDS

    def tick() -> None:
        nonlocal handoff
        if handoff is not None and monotonic() >= handoff:
            handoff = None
            try:
                armed = controller.arm()
            except OSError:
                armed = False
            print(
                "AURA control lease active."
                if armed
                else "AURA control lease not granted.",
                flush=True,
            )
        controller.tick()

    ipc.serve_status(announce, operate=controller.command, tick=tick)


if __name__ == "__main__":
    raise SystemExit(main())
