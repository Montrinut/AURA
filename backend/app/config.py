"""Validated startup settings and runtime directory configuration."""

import logging
import os
import tomllib
from ipaddress import ip_address
from pathlib import Path
from typing import Annotated

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    StringConstraints,
    ValidationError,
    field_validator,
)

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8000
LOGGER = logging.getLogger(__name__)


class ConfigurationError(ValueError):
    """A configuration failure with a message suitable for startup logs."""


class OllamaSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)

    model: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)] = (
        "qwen3:1.7b"
    )
    num_ctx: StrictInt = Field(default=2048, ge=1)
    keep_alive: (
        StrictInt
        | Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
    ) = "5m"
    think: bool = False
    vision_model: (
        Annotated[
            str,
            StringConstraints(
                min_length=1,
                max_length=128,
                pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.-]*(:[a-zA-Z0-9][a-zA-Z0-9_.-]*)?$",
            ),
        ]
        | None
    ) = None


class MaintenanceSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)

    backup_retention_days: StrictInt = Field(default=30, ge=1, le=3650)
    log_retention_days: StrictInt = Field(default=30, ge=1, le=3650)


class MonitoringSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)

    interval_seconds: StrictInt = Field(default=15, ge=5, le=3600)


class RoutingSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)

    local_model_min_available_ram_mib: StrictInt = Field(default=1024, ge=0)
    local_model_min_available_cpu_percent: StrictInt = Field(default=5, ge=0, le=100)
    local_model_min_free_vram_mib: StrictInt = Field(default=0, ge=0)
    local_model_min_battery_percent: StrictInt = Field(default=15, ge=0, le=100)


class CLIWorkerSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)

    codex_roots: tuple[Path, ...] = ()
    claude_roots: tuple[Path, ...] = ()

    @field_validator("codex_roots", "claude_roots")
    @classmethod
    def validate_roots(cls, roots: tuple[Path, ...]) -> tuple[Path, ...]:
        if any(not path.is_absolute() for path in roots):
            raise ValueError("CLI installation roots must be absolute")
        return roots


class McpSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)

    fixture_enabled: StrictBool = False
    timeout_seconds: StrictInt = Field(default=5, ge=1, le=10)


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)

    data_dir: Path
    host: str = DEFAULT_HOST
    port: StrictInt = Field(default=DEFAULT_PORT, ge=1, le=65535)
    ollama: OllamaSettings = Field(default_factory=OllamaSettings)
    maintenance: MaintenanceSettings = Field(default_factory=MaintenanceSettings)
    monitoring: MonitoringSettings = Field(default_factory=MonitoringSettings)
    routing: RoutingSettings = Field(default_factory=RoutingSettings)
    cli_workers: CLIWorkerSettings = Field(default_factory=CLIWorkerSettings)
    mcp: McpSettings = Field(default_factory=McpSettings)

    @field_validator("data_dir")
    @classmethod
    def validate_data_dir(cls, path: Path) -> Path:
        if not path.is_absolute():
            raise ValueError("data_dir must be an absolute path")

        resolved = path.resolve()
        app_dir = Path(__file__).resolve().parent
        if app_dir.parent.name == "backend" and resolved.is_relative_to(
            app_dir.parents[1]
        ):
            raise ValueError("data_dir must be outside the repository")
        return resolved

    @field_validator("host")
    @classmethod
    def normalize_host(cls, host: str) -> str:
        if host.casefold() == "localhost":
            return DEFAULT_HOST
        return str(ip_address(host))

    @field_validator("port", mode="before")
    @classmethod
    def parse_port(cls, port: object) -> object:
        if isinstance(port, str):
            return int(port)
        return port


def load_settings(*, allow_non_loopback: bool = False) -> Settings:
    """Apply process environment values over the user TOML and defaults."""
    local_app_data = Path(os.environ.get("LOCALAPPDATA", ""))
    if not local_app_data.is_absolute():
        raise ConfigurationError("LOCALAPPDATA must be set to an absolute path.")
    config_dir = local_app_data / "AURA"

    values: dict[str, object] = {"data_dir": config_dir}
    try:
        with (config_dir / "config.toml").open("rb") as config_file:
            values.update(tomllib.load(config_file))
    except FileNotFoundError:
        pass
    except (OSError, UnicodeError, tomllib.TOMLDecodeError):
        raise ConfigurationError("Could not read AURA config.toml.") from None

    for field in ("data_dir", "host", "port"):
        value = os.environ.get(f"AURA_{field.upper()}")
        if value is not None and (field != "data_dir" or value):
            values[field] = value

    try:
        settings = Settings.model_validate(values)
    except (OSError, ValidationError):
        raise ConfigurationError(
            "Invalid AURA settings. Check data_dir, host, and port."
        ) from None

    if not ip_address(settings.host).is_loopback:
        if not allow_non_loopback:
            raise ConfigurationError(
                "A non-loopback host requires --allow-non-loopback."
            )
        LOGGER.warning("AURA is configured to listen on a non-loopback address.")
    return settings
