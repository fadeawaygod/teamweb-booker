from datetime import date
from io import BytesIO, TextIOWrapper
from unittest.mock import Mock

import pytest

from teamweb_booker.cli import (
    EXIT_FAILED,
    EXIT_PARTIAL,
    EXIT_SUCCESS,
    PROJECT_ROOT,
    exit_code_for,
    parse_args,
    decide_run_at,
    run_setup,
    wants_interactive,
)
from teamweb_booker.models import BookingOutcome, OutcomeStatus


@pytest.fixture(autouse=True)
def prepare_model(monkeypatch):
    prepare = Mock(side_effect=lambda path=None: path)
    monkeypatch.setattr("teamweb_booker.ocr_model.ensure_model", prepare)
    return prepare


def test_given_no_subcommand_when_parsing_then_defaults_to_book():
    args = parse_args([])

    assert args.command == "book"
    assert args.config == str(PROJECT_ROOT / "config.toml")
    assert args.log_file == str(PROJECT_ROOT / "booking.log")
    assert args.now is False
    assert args.dry_run is False
    assert args.date is None


def test_windows_redirected_output_supports_chinese_paths(monkeypatch):
    from teamweb_booker import cli

    buffer = BytesIO()
    stream = TextIOWrapper(buffer, encoding="cp1252")
    monkeypatch.setattr(cli.sys, "platform", "win32")
    monkeypatch.setattr(cli.sys, "stdout", stream)
    with pytest.raises(SystemExit):
        cli.main(["--help"])
    stream.write("免安裝 version")
    stream.flush()
    assert buffer.getvalue().decode("utf-8").endswith("免安裝 version")


def test_given_book_options_when_parsing_then_values_are_set():
    args = parse_args(["book", "--now", "--dry-run", "--date", "2026-12-10", "--config", "x.toml"])

    assert (args.now, args.dry_run, args.date, args.config) == (True, True, date(2026, 12, 10), "x.toml")


def test_given_invalid_date_when_parsing_then_exits():
    with pytest.raises(SystemExit):
        parse_args(["book", "--date", "12/10"])


def test_given_courts_subcommand_when_parsing_then_location_and_category_read():
    args = parse_args(["courts", "TMHK", "Badminton"])

    assert (args.command, args.location_id, args.category_id) == ("courts", "TMHK", "Badminton")


@pytest.mark.parametrize(
    ("status", "expected"),
    [(OutcomeStatus.SUCCESS, EXIT_SUCCESS), (OutcomeStatus.PARTIAL, EXIT_PARTIAL), (OutcomeStatus.FAILED, EXIT_FAILED)],
)
def test_when_mapping_outcome_then_exit_code_matches(status, expected):
    assert exit_code_for(BookingOutcome(status, ())) == expected


def test_given_setup_subcommand_when_parsing_then_command_is_setup():
    assert parse_args(["setup"]).command == "setup"


def test_given_no_config_when_running_setup_then_installs_requirements_and_copies_example(tmp_path, prepare_model):
    (tmp_path / "requirements.txt").write_text("requests\n", encoding="utf-8")
    (tmp_path / "config.example.toml").write_text("# example\n", encoding="utf-8")
    commands = []

    code = run_setup(tmp_path, runner=lambda cmd: commands.append(cmd) or 0)

    assert code == EXIT_SUCCESS
    assert commands and commands[0][1:] == ["-m", "pip", "install", "-r", str(tmp_path / "requirements.txt")]
    assert (tmp_path / "config.toml").read_text(encoding="utf-8") == "# example\n"
    prepare_model.assert_called_once_with(tmp_path / ".models" / "ddddocr-common.onnx")


def test_given_existing_config_when_running_setup_then_config_is_not_overwritten(tmp_path):
    (tmp_path / "requirements.txt").write_text("requests\n", encoding="utf-8")
    (tmp_path / "config.example.toml").write_text("# example\n", encoding="utf-8")
    (tmp_path / "config.toml").write_text("# mine\n", encoding="utf-8")

    run_setup(tmp_path, runner=lambda cmd: 0)

    assert (tmp_path / "config.toml").read_text(encoding="utf-8") == "# mine\n"


def test_given_pip_failure_when_running_setup_then_failed_exit_code(tmp_path, prepare_model):
    (tmp_path / "requirements.txt").write_text("requests\n", encoding="utf-8")
    (tmp_path / "config.example.toml").write_text("# example\n", encoding="utf-8")

    assert run_setup(tmp_path, runner=lambda cmd: 1) == EXIT_FAILED
    assert not (tmp_path / "config.toml").exists()
    prepare_model.assert_not_called()


def test_portable_setup_never_executes_pip_or_overwrites_credentials(tmp_path, monkeypatch, prepare_model):
    from teamweb_booker import cli

    monkeypatch.setattr(cli.sys, "frozen", True, raising=False)
    (tmp_path / "config.toml").write_text("saved credentials", encoding="utf-8")
    runner = Mock(side_effect=AssertionError("Portable setup must not run pip"))
    assert run_setup(tmp_path, runner=runner) == EXIT_SUCCESS
    runner.assert_not_called()
    prepare_model.assert_called_once()
    assert (tmp_path / "config.toml").read_text() == "saved credentials"


@pytest.mark.parametrize("recognized, expected", [("Ab12", EXIT_SUCCESS), ("wrong", EXIT_FAILED)])
def test_doctor_checks_ocr_without_booking(monkeypatch, recognized, expected):
    from teamweb_booker import cli

    solver = Mock()
    solver.solve.return_value = recognized
    monkeypatch.setattr("teamweb_booker.captcha.OcrCaptchaSolver", lambda: solver)
    assert cli.main(["doctor"]) == expected
    solver.solve.assert_called_once()


def test_model_download_failure_makes_setup_fail_with_actionable_message(tmp_path, prepare_model, capsys):
    prepare_model.side_effect = RuntimeError("Download failed; run python main.py setup again")

    assert run_setup(tmp_path, runner=lambda cmd: 0) == EXIT_FAILED
    assert "setup again" in capsys.readouterr().err
    assert not (tmp_path / "config.toml").exists()


def test_given_no_arguments_when_deciding_mode_then_interactive():
    assert wants_interactive([]) is True


@pytest.mark.parametrize("argv", [["book"], ["book", "--now"], ["courts", "TMHK", "Badminton"], ["setup"], ["--now"]])
def test_given_any_argument_when_deciding_mode_then_not_interactive(argv):
    assert wants_interactive(argv) is False


def test_given_no_terminal_when_running_without_arguments_then_fails_with_hint(monkeypatch, capsys):
    from teamweb_booker import cli

    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: False, raising=False)

    assert cli.main([]) == EXIT_FAILED
    assert "python main.py book" in capsys.readouterr().err


def test_given_run_immediately_when_deciding_run_time_then_none():
    from datetime import datetime, time

    from teamweb_booker.scheduler import TAIPEI

    now = datetime(2026, 12, 7, 10, 0, tzinfo=TAIPEI)

    assert decide_run_at(now, time(6, 0), run_immediately=True, date_open=False) is None


def test_given_target_date_already_open_when_deciding_run_time_then_none():
    from datetime import datetime, time

    from teamweb_booker.scheduler import TAIPEI

    now = datetime(2026, 12, 7, 10, 0, tzinfo=TAIPEI)

    assert decide_run_at(now, time(6, 0), run_immediately=False, date_open=True) is None


def test_given_target_date_not_open_or_unknown_when_deciding_run_time_then_next_run():
    from datetime import datetime, time

    from teamweb_booker.scheduler import TAIPEI

    now = datetime(2026, 12, 7, 10, 0, tzinfo=TAIPEI)
    expected = datetime(2026, 12, 8, 6, 0, tzinfo=TAIPEI)

    assert decide_run_at(now, time(6, 0), run_immediately=False, date_open=False) == expected
    assert decide_run_at(now, time(6, 0), run_immediately=False, date_open=None) == expected


def test_when_account_saver_called_then_credentials_written_to_config(tmp_path):
    import tomllib

    from teamweb_booker.cli import make_account_saver
    from teamweb_booker.config import AccountConfig

    config = tmp_path / "config.toml"
    saver = make_account_saver(config, tmp_path / "missing.example.toml", AccountConfig("u", "p"))

    saver()

    assert tomllib.loads(config.read_text(encoding="utf-8"))["account"] == {"username": "u", "password": "p"}
