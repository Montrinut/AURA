import asyncio
import traceback
from pathlib import Path
from unittest.mock import patch

import pytest

from app.config import ConfigurationError, load_settings
from app.main import app, create_app, main


@pytest.fixture
def default_data_dir(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    for variable in (
        "AURA_DATA_DIR",
        "AURA_HOST",
        "AURA_PORT",
        "AURA_ALLOW_NON_LOOPBACK",
    ):
        monkeypatch.delenv(variable, raising=False)
    return tmp_path / "AURA"


def write_config(directory: Path, content: str) -> None:
    directory.mkdir()
    (directory / "config.toml").write_text(content, encoding="utf-8")


def test_defaults_and_directory_creation_at_startup(default_data_dir: Path) -> None:
    settings = load_settings()
    assert settings.data_dir == default_data_dir.resolve()
    assert settings.host == "127.0.0.1"
    assert settings.port == 8000
    assert settings.monitoring.interval_seconds == 15
    assert not settings.cli_workers.codex_roots
    assert not settings.cli_workers.claude_roots
    assert not default_data_dir.exists()

    async def start_application() -> None:
        async with app.router.lifespan_context(app):
            assert app.state.settings == settings
            assert default_data_dir.is_dir()

    asyncio.run(start_application())


def test_monitoring_interval_is_configurable(default_data_dir: Path) -> None:
    write_config(default_data_dir, "[monitoring]\ninterval_seconds = 45\n")
    assert load_settings().monitoring.interval_seconds == 45


@pytest.mark.parametrize("value", ["0", "3601", "true", "10.5", '"20"'])
def test_rejects_invalid_monitoring_interval(
    default_data_dir: Path, value: str
) -> None:
    write_config(default_data_dir, f"[monitoring]\ninterval_seconds = {value}\n")
    with pytest.raises(ConfigurationError, match="Invalid AURA settings"):
        load_settings()


def test_environment_overrides_toml_and_toml_provides_defaults(
    default_data_dir: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    toml_dir = tmp_path / "toml-data"
    env_dir = tmp_path / "env-data"
    write_config(default_data_dir, f'data_dir = "{toml_dir.as_posix()}"\nport = 9000\n')
    monkeypatch.setenv("AURA_DATA_DIR", "")
    settings = load_settings()
    assert settings.data_dir == toml_dir.resolve()
    assert settings.host == "127.0.0.1"
    assert settings.port == 9000

    monkeypatch.setenv("AURA_DATA_DIR", str(env_dir))
    monkeypatch.setenv("AURA_HOST", "::1")
    settings = load_settings()
    assert settings.data_dir == env_dir.resolve()
    assert settings.host == "::1"
    assert settings.port == 9000

    monkeypatch.setenv("AURA_PORT", "9001")
    assert load_settings().port == 9001


def test_cli_passes_loopback_settings_to_uvicorn(default_data_dir: Path) -> None:
    with patch("app.main.uvicorn.run") as run:
        main()

    assert run.call_count == 1
    assert run.call_args.kwargs == {
        "host": "127.0.0.1",
        "port": 8000,
        "proxy_headers": True,
        "forwarded_allow_ips": "127.0.0.1,::1",
        "access_log": False,
    }
    assert not default_data_dir.exists()


def test_cli_requires_flag_for_non_loopback_host(
    default_data_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    write_config(default_data_dir, 'host = "192.0.2.10"\nport = 9000\n')
    monkeypatch.setenv("AURA_ALLOW_NON_LOOPBACK", "true")

    with patch("app.main.uvicorn.run") as run:
        with pytest.raises(SystemExit, match=r"^2$"):
            main()
        assert "requires --allow-non-loopback" in capsys.readouterr().err
        run.assert_not_called()
        assert not caplog.records

        with pytest.raises(SystemExit, match=r"^2$"):
            main(["--allow"])
        run.assert_not_called()

        main(["--allow-non-loopback"])
        assert run.call_count == 1
        assert run.call_args.kwargs["host"] == "192.0.2.10"
        assert run.call_args.kwargs["port"] == 9000
        assert "listen on a non-loopback address" in caplog.text


def test_startup_creates_nested_overridden_directory(
    monkeypatch: pytest.MonkeyPatch, default_data_dir: Path, tmp_path: Path
) -> None:
    override = tmp_path / "runtime" / "aura"
    monkeypatch.setenv("AURA_DATA_DIR", str(override))
    settings = load_settings()
    application = create_app(settings)
    assert not override.exists()

    async def start_application() -> None:
        async with application.router.lifespan_context(application):
            assert application.state.settings == settings
            assert override.is_dir()

    asyncio.run(start_application())
    assert not default_data_dir.exists()


def test_startup_reports_directory_creation_failure(
    monkeypatch: pytest.MonkeyPatch, default_data_dir: Path
) -> None:
    runtime_file = default_data_dir.with_name("runtime-file")
    runtime_file.write_text("file in place of directory", encoding="utf-8")
    monkeypatch.setenv("AURA_DATA_DIR", str(runtime_file))
    settings = load_settings()
    application = create_app(settings)

    async def start_application() -> None:
        async with application.router.lifespan_context(application):
            pytest.fail("startup succeeded with a file in place of the data directory")

    with pytest.raises(ConfigurationError, match="Could not create"):
        asyncio.run(start_application())


@pytest.mark.parametrize(
    ("field", "content"),
    [
        ("unknown TOML field", 'api_key = "sentinel-secret"'),
        ("malformed TOML", 'host = "sentinel-secret'),
        ("TOML opt-in", "allow_non_loopback = true"),
        ("invalid port", "port = true"),
        ("relative CLI installation", '[cli_workers]\ncodex_roots = ["relative"]'),
    ],
)
def test_config_failures_omit_values_and_keys(
    default_data_dir: Path, caplog: pytest.LogCaptureFixture, field: str, content: str
) -> None:
    write_config(default_data_dir, content)
    with pytest.raises(ConfigurationError) as error:
        load_settings()

    displayed = "".join(traceback.format_exception(error.value)) + caplog.text
    assert "sentinel-secret" not in displayed, field
    assert "api_key" not in displayed, field


def test_allowlists_process_settings_and_rejects_repo_data_dir(
    default_data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AURA_API_KEY", "sentinel-secret")
    assert set(load_settings().model_dump()) == {
        "data_dir",
        "host",
        "port",
        "ollama",
        "maintenance",
        "monitoring",
        "routing",
        "cli_workers",
        "mcp",
    }

    repo = Path(__file__).resolve().parents[2]
    monkeypatch.setenv("AURA_DATA_DIR", str(repo / "runtime"))
    with pytest.raises(ConfigurationError, match="Invalid AURA settings"):
        load_settings()


def test_cli_settings_enable_only_the_configured_provider(default_data_dir: Path) -> None:
    install = default_data_dir.parent / "trusted-cli"
    write_config(default_data_dir, f"[cli_workers]\ncodex_roots = ['{install.as_posix()}']")
    assert load_settings().cli_workers.codex_roots == (install,)
    assert load_settings().cli_workers.claude_roots == ()


def test_mcp_fixture_is_off_until_enabled_in_host_config(default_data_dir: Path) -> None:
    assert not load_settings().mcp.fixture_enabled
    write_config(default_data_dir, "[mcp]\nfixture_enabled = true\ntimeout_seconds = 3")
    settings = load_settings().mcp
    assert settings.fixture_enabled and settings.timeout_seconds == 3


@pytest.mark.parametrize(
    "content", ['fixture_enabled = "true"', "timeout_seconds = 11", 'command = "anything"'],
)
def test_mcp_rejects_unsafe_configuration(default_data_dir: Path, content: str) -> None:
    write_config(default_data_dir, f"[mcp]\n{content}")
    with pytest.raises(ConfigurationError, match="Invalid AURA settings"):
        load_settings()
