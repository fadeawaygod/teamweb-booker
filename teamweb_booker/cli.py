"""Command line interface (entry point: main.py at the project root).

Usage:
    python main.py                               # interactive mode
    python main.py setup
    python main.py book [--config PATH] [--now] [--dry-run] [--date YYYY-MM-DD]
    python main.py courts <LOCATION_ID> <CATEGORY_ID>

Only standard-library modules are imported at module level so that `setup`
works before third-party dependencies are installed.
"""
from __future__ import annotations

import argparse
import dataclasses
import logging
import os
import shutil
import subprocess
import sys
from datetime import date, datetime, time
from pathlib import Path
from typing import Callable, Sequence

from .config import AccountConfig, Config, ConfigError, load_config, load_runtime_settings
from .models import BookingOutcome, OutcomeStatus
from .paths import application_root

EXIT_SUCCESS = 0
EXIT_FAILED = 1
EXIT_PARTIAL = 2

PROJECT_ROOT = application_root()
DEFAULT_CONFIG = PROJECT_ROOT / "config.toml"
EXAMPLE_CONFIG = PROJECT_ROOT / "config.example.toml"
DEFAULT_LOG_FILE = PROJECT_ROOT / "booking.log"
COMMANDS = {"book", "courts", "setup", "doctor"}

logger = logging.getLogger("teamweb_booker")

CommandRunner = Callable[[list[str]], int]


def parse_args(argv: Sequence[str]) -> argparse.Namespace:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--log-file", default=str(DEFAULT_LOG_FILE), help="log file path ('' to disable)")
    common.add_argument("-v", "--verbose", action="store_true", help="enable debug logging")

    program = Path(sys.executable).name if getattr(sys, "frozen", False) else "main.py"
    parser = argparse.ArgumentParser(prog=program, description="Auto booking for teamweb.sporetrofit.com")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("setup", help="install dependencies and create config.toml from the example")
    sub.add_parser("doctor", help="verify OCR locally without logging in or booking")

    book = sub.add_parser("book", parents=[common], help="book courts (default command)")
    book.add_argument("--config", default=str(DEFAULT_CONFIG), help="config file (default: config.toml)")
    book.add_argument("--now", action="store_true", help="start immediately instead of waiting for run_at")
    book.add_argument("--dry-run", action="store_true", help="do everything except the final reservation")
    book.add_argument("--date", type=_iso_date, help="target date YYYY-MM-DD (overrides config)")

    courts = sub.add_parser("courts", parents=[common], help="list court IDs of a location/category")
    courts.add_argument("location_id", help="e.g. TMHK")
    courts.add_argument("category_id", help="e.g. Badminton")

    argv = list(argv)
    if not argv or argv[0] not in COMMANDS | {"-h", "--help"}:
        argv.insert(0, "book")
    return parser.parse_args(argv)


def _iso_date(text: str) -> date:
    try:
        return date.fromisoformat(text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"invalid date (expected YYYY-MM-DD): {text}") from exc


def exit_code_for(outcome: BookingOutcome) -> int:
    return {
        OutcomeStatus.SUCCESS: EXIT_SUCCESS,
        OutcomeStatus.PARTIAL: EXIT_PARTIAL,
        OutcomeStatus.FAILED: EXIT_FAILED,
    }[outcome.status]


def wants_interactive(argv: Sequence[str]) -> bool:
    return len(argv) == 0


def decide_run_at(now: datetime, run_at: time, run_immediately: bool, date_open: bool | None) -> datetime | None:
    """None means start now: requested explicitly, or the target date is already reservable."""
    from .scheduler import next_run_at

    if run_immediately or date_open is True:
        return None
    return next_run_at(now, run_at)


def main(argv: Sequence[str] | None = None) -> int:
    # Windows redirects can select encodings that cannot represent Chinese paths.
    if sys.platform == "win32":
        for stream in (sys.stdout, sys.stderr):
            if hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8")
    argv = sys.argv[1:] if argv is None else list(argv)
    if wants_interactive(argv):
        return _run_interactive()

    args = parse_args(argv)
    if args.command == "setup":
        return run_setup(PROJECT_ROOT)
    if args.command == "doctor":
        return _run_guarded(_check_ocr)

    _setup_logging(args.log_file, args.verbose)
    try:
        if args.command == "courts":
            return _run_guarded(lambda: _list_courts(args.location_id, args.category_id))
        return _run_guarded(lambda: _book(args))
    except KeyboardInterrupt:
        logger.warning("Interrupted by user")
        return EXIT_FAILED


# ---- setup ---------------------------------------------------------------


def run_setup(root: Path, runner: CommandRunner | None = None) -> int:
    """Install dependencies, prepare the OCR model, and create config.toml if missing."""
    runner = runner or _run_command
    requirements = root / "requirements.txt"
    if not getattr(sys, "frozen", False):
        print(f"Installing dependencies from {requirements} ...")
        if runner([sys.executable, "-m", "pip", "install", "-r", str(requirements)]) != 0:
            print("Dependency installation failed.", file=sys.stderr)
            return EXIT_FAILED

    from .ocr_model import ensure_model

    print("Preparing OCR model (about 52 MiB on first download) ...")
    try:
        if getattr(sys, "frozen", False):
            ensure_model()
        else:
            ensure_model(root / ".models" / "ddddocr-common.onnx")
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_FAILED

    config, example = root / "config.toml", root / "config.example.toml"
    if config.exists():
        print(f"{config} already exists, left unchanged.")
    else:
        shutil.copyfile(example, config)
        print(f"Created {config}. Edit it before running.")
    print("Setup done.")
    return EXIT_SUCCESS


def _check_ocr() -> int:
    from .captcha import OcrCaptchaSolver

    image = Path(__file__).with_name("data") / "ocr-test.png"
    result = OcrCaptchaSolver().solve(image.read_bytes())
    if result != "Ab12":
        raise RuntimeError(f"OCR self-test failed: expected Ab12, got {result!r}")
    print("OCR self-test passed. No login or booking requests were sent.")
    return EXIT_SUCCESS


def _run_command(command: list[str]) -> int:
    return subprocess.call(command)


# ---- commands requiring third-party packages -----------------------------


def _run_guarded(command: Callable[[], int]) -> int:
    try:
        import requests

        from .booker import LoginFailedError
        from .client import ApiError
    except ImportError as exc:
        logger.error("Missing dependency (%s). Run: python main.py setup", exc)
        return EXIT_FAILED

    try:
        return command()
    except (ConfigError, LoginFailedError, ApiError, RuntimeError, requests.RequestException) as exc:
        logger.error("%s", exc)
        return EXIT_FAILED


def _run_interactive() -> int:
    if not sys.stdin.isatty():
        print(
            "Interactive mode needs a terminal. For scheduled runs use: python main.py book",
            file=sys.stderr,
        )
        return EXIT_FAILED
    _setup_logging(str(DEFAULT_LOG_FILE), verbose=False)
    try:
        return _run_guarded(_interactive_booking)
    except (KeyboardInterrupt, EOFError):
        print("\n已取消。")
        return EXIT_FAILED


def _interactive_booking() -> int:
    import getpass

    from .client import TeamwebClient
    from .interactive import Console, collect_booking_request
    from .scheduler import SystemClock

    settings = load_runtime_settings(DEFAULT_CONFIG, env=os.environ)
    client = TeamwebClient(request_config=settings.request)
    console = Console(input=input, secret=getpass.getpass, output=print)
    print("載入場館清單中...")
    result = collect_booking_request(client, settings, SystemClock().now(), console)
    if result is None:
        return EXIT_SUCCESS
    on_login_success = None
    if result.prompted_account:
        on_login_success = make_account_saver(DEFAULT_CONFIG, EXAMPLE_CONFIG, result.config.account)
    return _execute_booking(
        result.config,
        run_immediately=result.run_immediately,
        dry_run=False,
        client=client,
        on_login_success=on_login_success,
    )


def make_account_saver(config_path: Path, example_path: Path, account: AccountConfig) -> Callable[[], None]:
    """Return a callback that remembers verified credentials in config.toml."""

    def save() -> None:
        from .credential_store import save_account

        save_account(config_path, example_path, account)
        logger.info("Account saved to %s", config_path)

    return save


def _list_courts(location_id: str, category_id: str) -> int:
    from .client import TeamwebClient

    courts = TeamwebClient().list_courts(location_id, category_id)
    if not courts:
        logger.error("No courts found for %s / %s", location_id, category_id)
        return EXIT_FAILED
    for court_id, name in courts:
        print(f"{court_id}\t{name}")
    return EXIT_SUCCESS


def _book(args: argparse.Namespace) -> int:
    config = load_config(args.config, env=os.environ)
    if args.date:
        config = dataclasses.replace(config, target=dataclasses.replace(config.target, date=args.date))
    return _execute_booking(config, run_immediately=args.now, dry_run=args.dry_run)


def _execute_booking(
    config: Config,
    run_immediately: bool,
    dry_run: bool,
    client=None,
    on_login_success: Callable[[], None] | None = None,
) -> int:
    import random

    from .booker import Booker
    from .captcha import OcrCaptchaSolver
    from .client import TeamwebClient
    from .opening import is_open_for_booking
    from .scheduler import SystemClock

    client = client or TeamwebClient(request_config=config.request)
    target = config.target
    date_open = None
    if not run_immediately and target.date is not None:
        date_open = is_open_for_booking(client, target.location_id, target.courts[0], target.date)
        if date_open:
            logger.info("%s is already reservable, booking immediately", target.date)
    clock = SystemClock()
    run_at = decide_run_at(clock.now(), config.schedule.run_at, run_immediately, date_open)
    booker = Booker(
        client=client,
        solver=OcrCaptchaSolver(),
        config=config,
        clock=clock,
        rng=random.SystemRandom(),
        dry_run=dry_run,
        on_login_success=on_login_success,
    )
    outcome = booker.run(run_at)
    _report(outcome, dry_run)
    return exit_code_for(outcome)


def _report(outcome: BookingOutcome, dry_run: bool) -> None:
    logger.info("Result: %s - %s", outcome.status.value.upper(), outcome.message)
    for booked in outcome.booked:
        logger.info("  %s %s  LUID=%s", booked.slot.court_id, booked.slot.label, booked.luid)
    if outcome.booked and not dry_run:
        logger.info("Please complete payment in the app / website before the deadline.")
    if outcome.status is OutcomeStatus.PARTIAL:
        logger.warning("Only part of the time window was booked. Cancel or complete it manually.")


def _setup_logging(log_file: str, verbose: bool) -> None:
    formatter = logging.Formatter("%(asctime)s.%(msecs)03d [%(levelname)s] %(message)s", "%Y-%m-%d %H:%M:%S")
    handlers: list[logging.Handler] = [logging.StreamHandler(sys.stdout)]
    if log_file:
        handlers.append(logging.FileHandler(log_file, encoding="utf-8"))
    for handler in handlers:
        handler.setFormatter(formatter)
    root = logging.getLogger()
    root.handlers[:] = handlers
    root.setLevel(logging.DEBUG if verbose else logging.INFO)
    logging.getLogger("urllib3").setLevel(logging.WARNING)
