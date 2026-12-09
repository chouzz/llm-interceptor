"""
Configuration management for LLM Interceptor.

Supports loading from TOML/YAML files or environment variables.
"""

import os
import re
import sys
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field, model_validator

if sys.version_info >= (3, 11):
    import tomllib
else:
    import tomli as tomllib


class FilterConfig(BaseModel):
    """URL filtering configuration."""

    # Patterns to include (regex patterns, used internally for built-in providers)
    include_patterns: list[str] = Field(
        default_factory=lambda: [
            r".*api\.anthropic\.com.*",
            r".*api\.openai\.com.*",
            r".*generativelanguage\.googleapis\.com.*",
            r".*aiplatform\.googleapis\.com.*",
            r".*cloudcode-pa\.googleapis\.com/.*:(?:stream)?generateContent.*",
            r".*api\.together\.xyz.*",
            r".*api\.groq\.com.*",
            r".*api\.mistral\.ai.*",
            r".*api\.cohere\.ai.*",
            r".*api\.deepseek\.com.*",
        ]
    )
    # Patterns to exclude (regex patterns, takes precedence)
    exclude_patterns: list[str] = Field(default_factory=list)
    # Glob patterns to include (user-friendly, e.g. "*api.example.com*")
    include_globs: list[str] = Field(default_factory=list)
    # Glob patterns to exclude (user-friendly, takes precedence)
    exclude_globs: list[str] = Field(default_factory=list)


class MaskingConfig(BaseModel):
    """Sensitive data masking configuration."""

    # Mask Authorization headers
    mask_auth_headers: bool = True
    # Header names to mask
    sensitive_headers: list[str] = Field(
        default_factory=lambda: ["authorization", "x-api-key", "api-key", "x-goog-api-key"]
    )
    # Body fields to mask (dot notation for nested)
    sensitive_body_fields: list[str] = Field(default_factory=list)
    # Mask pattern for API keys
    mask_pattern: str = "***MASKED***"


class ProxyConfig(BaseModel):
    """Proxy server configuration."""

    host: str = "127.0.0.1"
    port: int = 9090
    # SSL verification mode
    ssl_insecure: bool = False
    # Hosts to bypass (no interception); passed to mitmproxy ignore_hosts
    no_proxy: list[str] | None = None
    # Path to PEM file or CA bundle for trusting upstream (e.g. corporate proxy) certificates
    upstream_ca_cert: str | None = None


class StorageConfig(BaseModel):
    """Storage configuration."""

    # SQLite database path (default: <trace_dir>/lli.db)
    db_path: str | None = None
    # Persist raw SSE chunks into raw_chunks table (disabled by default to save space)
    save_raw_chunks: bool = False
    # In manual watch mode (or fallback="ignore" in auto mode), persist unmatched/idle traffic
    capture_idle: bool = False
    # Legacy JSONL options (kept for backward compatibility with existing lli.toml files)
    output_file: str = "lli_trace.jsonl"
    pretty_json: bool = False
    max_file_size_mb: int = 0


class LoggingConfig(BaseModel):
    """Logging configuration."""

    level: str = "INFO"
    format: str = "%(asctime)s | %(levelname)-8s | %(message)s"
    # Log to file as well
    log_file: str | None = None


class SessionRuleConfig(BaseModel):
    """Rule for extracting an external session ID from a request."""

    name: str
    header: str | None = None
    body_path: str | None = None
    regex: str | None = None
    url_glob: str | None = None
    url_regex: str | None = None
    header_match: dict[str, str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _validate_rule(self) -> "SessionRuleConfig":
        """Ensure extraction source is specified and regex patterns compile."""
        if not self.header and not self.body_path:
            raise ValueError("SessionRuleConfig requires at least one of 'header' or 'body_path'")
        if self.regex is not None:
            try:
                re.compile(self.regex)
            except re.error as exc:
                raise ValueError(f"Invalid session rule regex {self.regex!r}: {exc}") from exc
        if self.url_regex is not None:
            try:
                re.compile(self.url_regex, re.IGNORECASE)
            except re.error as exc:
                raise ValueError(
                    f"Invalid session rule url_regex {self.url_regex!r}: {exc}"
                ) from exc
        return self


class SessionConfig(BaseModel):
    """Session detection and lifecycle configuration for watch mode."""

    mode: Literal["auto", "manual"] = "auto"
    idle_timeout_seconds: int = Field(default=300, ge=0)
    fallback: Literal["conversation_prefix", "idle_window", "unassigned", "ignore"] = (
        "conversation_prefix"
    )
    fallback_idle_seconds: int = Field(default=180, ge=1)
    enable_builtin_rules: bool = True
    enable_wildcard_header: bool = True
    rules: list[SessionRuleConfig] = Field(default_factory=list)


class LLIConfig(BaseModel):
    """Main configuration model for LLM Interceptor."""

    proxy: ProxyConfig = Field(default_factory=ProxyConfig)
    filter: FilterConfig = Field(default_factory=FilterConfig)
    masking: MaskingConfig = Field(default_factory=MaskingConfig)
    storage: StorageConfig = Field(default_factory=StorageConfig)
    logging: LoggingConfig = Field(default_factory=LoggingConfig)
    session: SessionConfig = Field(default_factory=SessionConfig)


def load_config(config_path: str | Path | None = None) -> LLIConfig:
    """
    Load configuration from file or create default.

    Priority:
    1. Explicit config path
    2. ./lli.toml, ./lli.yaml, or ./lli.yml
    3. ~/.lli/config.toml, ~/.lli/config.yaml, or ~/.lli/config.yml
    4. $XDG_CONFIG_HOME/lli/config.{toml,yaml,yml} (~/.config/lli/)
    5. Environment variables
    6. Defaults

    Args:
        config_path: Optional explicit path to config file

    Returns:
        LLIConfig instance
    """
    config_data: dict[str, Any] = {}

    # Search paths for config files
    search_paths: list[Path] = []

    if config_path:
        search_paths.append(Path(config_path).expanduser())
    else:
        # Current directory
        search_paths.extend([Path("lli.toml"), Path("lli.yaml"), Path("lli.yml")])
        # Unified user LLI directory (~/.lli/)
        lli_dir = get_default_lli_dir()
        search_paths.extend(
            [
                lli_dir / "config.toml",
                lli_dir / "config.yaml",
                lli_dir / "config.yml",
            ]
        )
        # Legacy XDG user config directory
        config_home = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
        search_paths.extend(
            [
                config_home / "lli" / "config.toml",
                config_home / "lli" / "config.yaml",
                config_home / "lli" / "config.yml",
            ]
        )

    # Try to load from file
    for path in search_paths:
        if path.exists():
            config_data = _load_file(path)
            break

    # Apply environment variable overrides
    config_data = _apply_env_overrides(config_data)

    return LLIConfig(**config_data)


def _load_file(path: Path) -> dict[str, Any]:
    """Load configuration from TOML or YAML file."""
    content = path.read_text(encoding="utf-8")

    if path.suffix == ".toml":
        return dict(tomllib.loads(content))
    elif path.suffix in (".yaml", ".yml"):
        return dict(yaml.safe_load(content) or {})
    else:
        raise ValueError(f"Unsupported config file format: {path.suffix}")


def _normalize_no_proxy(value: list[str] | str | None) -> list[str]:
    """Convert no_proxy to list of strings (comma-split if string)."""
    if value is None:
        return []
    if isinstance(value, str):
        return [s.strip() for s in value.split(",") if s.strip()]
    return list(value)


def _apply_env_overrides(config: dict[str, Any]) -> dict[str, Any]:
    """Apply environment variable overrides to config."""
    # Normalize proxy.no_proxy from file (string -> list)
    if "proxy" in config and "no_proxy" in config["proxy"]:
        config["proxy"]["no_proxy"] = _normalize_no_proxy(config["proxy"]["no_proxy"])

    # Map environment variables to config paths
    env_mapping = {
        "LLI_PROXY_HOST": ("proxy", "host"),
        "LLI_PROXY_PORT": ("proxy", "port"),
        "LLI_DB_PATH": ("storage", "db_path"),
        "LLI_SAVE_RAW_CHUNKS": ("storage", "save_raw_chunks"),
        "LLI_CAPTURE_IDLE": ("storage", "capture_idle"),
        "LLI_OUTPUT_FILE": ("storage", "output_file"),
        "LLI_LOG_LEVEL": ("logging", "level"),
        "LLI_UPSTREAM_CA_CERT": ("proxy", "upstream_ca_cert"),
        "LLI_SESSION_MODE": ("session", "mode"),
    }

    for env_var, path in env_mapping.items():
        value = os.environ.get(env_var)
        if value is not None:
            _set_nested(config, path, value)

    # Handle LLI_NO_PROXY (comma-separated -> list)
    no_proxy_env = os.environ.get("LLI_NO_PROXY")
    if no_proxy_env is not None:
        if "proxy" not in config:
            config["proxy"] = {}
        config["proxy"]["no_proxy"] = _normalize_no_proxy(no_proxy_env)

    # Handle include patterns from env (comma-separated)
    include_patterns = os.environ.get("LLI_INCLUDE_PATTERNS")
    if include_patterns:
        if "filter" not in config:
            config["filter"] = {}
        config["filter"]["include_patterns"] = include_patterns.split(",")

    return config


def _set_nested(d: dict[str, Any], path: tuple[str, ...], value: Any) -> None:
    """Set a nested dictionary value."""
    for key in path[:-1]:
        d = d.setdefault(key, {})

    # Type conversion for certain fields
    if path[-1] == "port":
        value = int(value)
    elif path[-1] in {"save_raw_chunks", "capture_idle"} and isinstance(value, str):
        value = value.strip().lower() in {"1", "true", "yes", "on"}

    d[path[-1]] = value


def get_cert_path() -> Path:
    """Get the mitmproxy CA certificate path."""
    # mitmproxy stores certs in ~/.mitmproxy
    mitmproxy_dir = Path.home() / ".mitmproxy"
    return mitmproxy_dir / "mitmproxy-ca-cert.pem"


def get_cert_info() -> dict[str, Any]:
    """Get certificate installation information."""
    cert_path = get_cert_path()
    return {
        "cert_path": str(cert_path),
        "exists": cert_path.exists(),
        "mitmproxy_dir": str(cert_path.parent),
    }


def get_default_lli_dir() -> Path:
    """Return the unified per-user LLI directory (`~/.lli`)."""
    return Path.home() / ".lli"


def get_default_trace_dir() -> Path:
    """
    Get the default directory for trace storage (`~/.lli`).

    Returns ~/.lli on all platforms so default database files live at ~/.lli/lli.db
    regardless of the current working directory.
    """
    return get_default_lli_dir()


def get_legacy_os_trace_dir() -> Path:
    """Return the pre-v3.0.0 OS-specific default trace directory."""
    if sys.platform == "win32":
        app_data = os.environ.get("LOCALAPPDATA")
        base = Path(app_data) if app_data else Path.home() / "AppData" / "Local"
        return base / "llm-interceptor" / "traces"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Logs" / "llm-interceptor"
    cache_home = os.environ.get("XDG_CACHE_HOME")
    base = Path(cache_home) if cache_home else Path.home() / ".cache"
    return base / "llm-interceptor"


def get_legacy_trace_dirs(cwd: Path | None = None) -> list[Path]:
    """Return deduplicated pre-v3.0.0 legacy trace root directories in priority order."""
    base_cwd = cwd if cwd is not None else Path.cwd()
    raw_candidates = [base_cwd / "traces", get_legacy_os_trace_dir()]
    default_dir = get_default_trace_dir()

    def _safe_resolve(path: Path) -> Path:
        try:
            return path.resolve()
        except OSError:
            return path

    seen: set[Path] = {_safe_resolve(default_dir)}
    result: list[Path] = []
    for candidate in raw_candidates:
        resolved = _safe_resolve(candidate)
        if resolved in seen:
            continue
        seen.add(resolved)
        result.append(candidate)
    return result
