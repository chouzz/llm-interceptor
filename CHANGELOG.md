# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [3.5.0] - 2026-12-30

### Added

- **Config hot-reloading in watch mode** - Added live reloading of `config.toml` changes while running in watch mode (#161)
- **Statistical chart-to-Chat linking** - Linked Statistical tab charts to the corresponding request and Chat view with a synchronized active request indicator (#163)
- **Tool Calls per Request stacked bar chart** - Replaced the Tool Call Timeline line/scatter chart with a per-request stacked bar chart backed by `exchange.responseToolCalls` (avoiding `messages` history duplication), added a Peak Calls / Request KPI card, and enhanced Tool Call Counts with color swatches, share bars, and keyboard-accessible tool filtering (#166)

### Changed

- **Statistical bar chart proportions** - Capped bar widths (`maxBarSize={28}`), adapted category gaps by request density, added subtle top rounding on single bars, and added horizontal `XAxis` padding for sessions with few requests across Request Token Usage, Request Cache Token Usage, and Tool Calls per Request (#167)
- **README quick start** - Simplified the README quick start guide and added project badges (#165)

### Fixed

- **Tool call hover target and tooltip layout** - Tightened the inline tool call hover target and prevented tooltip text overlap in the Requests pane (#168)
- **Session deletion UX** - Selected the neighboring session automatically after deletion and replaced modal confirmation with inline confirmation (#162)
- **Export split-file cleanup** - Tightened `parse_split_file` matching to avoid deleting unrelated files on overwrite (#164)

## [3.4.0] - 2026-12-28

### Added

- **Response tool calls on request cards** - Extracted lightweight response tool call summaries (with truncated argument previews) across OpenAI Chat, OpenAI Responses, Anthropic, and Gemini, added SQLite schema v3 (`response_tool_calls_json`) with batched migration backfill, exposed `response_tool_calls` in session APIs, and rendered inline tool call badges (`+N` for parallel calls) with a scrollable hover popover in the Requests list (#157)
- **Cache token usage and hit rate chart** - Exposed cache token metrics in the session API and added cache token breakdown and hit rate visualization in the Web UI (#158)

### Fixed

- **Requests header badge wrapping** - Prevented the request count, total duration, and `failed` badges in the Requests pane header from wrapping onto two lines when the session name is long or the pane is narrow (#156)

## [3.3.0] - 2026-12-25

### Added

- **Mobile slide-over drawer and request stepper** - Added a responsive mobile layout with a slide-over sessions/requests drawer and previous/next request stepper controls (#152)

### Changed

- **CI test matrix** - Temporarily disabled `macos-latest` and streamlined the Python matrix to `3.11` across `ubuntu-latest` and `windows-latest` to avoid runner queueing (#154)

### Fixed

- **Request list spacing on live updates** - Preserved measured virtualized request item heights across `collapsed`/`expanded` modes, pruned only removed IDs on list updates, scoped scroll resets to session/filter/collapse changes, and lowered expanded `estimatedRowHeight` from `156` to `96` (#153)

## [3.2.0] - 2026-12-14

### Added

- **Built-in Hermes & OpenCode session headers** - Added `X-Hermes-Session-Id` (`hermes`) and `x-opencode-session` (`opencode`) to `BUILTIN_SESSION_RULES`, preserved upgrade continuity for legacy `wildcard:x-hermes-session-id` sessions, and documented Hermes Agent proxy integration in `docs/hermes-agent.md` (#148)
- **Host-only glob filter matching** - Matched host-only `--include` / `--exclude` globs directly against parsed URL hostnames (#146)

### Changed

- **Server response compression** - Enabled `GZipMiddleware(minimum_size=1024)` in the FastAPI server to compress large exchange payloads and static assets (#149)

### Fixed

- **Annotation payload bounds** - Bounded `AnnotationData` note lengths and entry counts in the server API (#145)

### Removed

- **Native Hermes Agent plugin (`integrations/hermes/`)** - Removed the separate Hermes plugin codebase, `README.md` sections, and CI jobs in favor of native `lli watch` proxy capture with `X-Hermes-Session-Id` (#150)

## [3.1.0] - 2026-12-11

### Added

- **Built-in Antigravity session ID rules** - Added automatic session detection rules for Antigravity traffic (#135)
- **Web UI footer version & commit display** - Displayed the running `lli` version and git commit in the sessions sidebar footer (#133)

### Changed

- **Architecture & module refactoring** - Introduced the `CaptureSink` seam and shared `timeutil` (#137), consolidated provider logic into `lli.providers` (#138), served normalized exchange metadata from backend to UI (#139), extracted legacy import/export from `TraceStore` and unified session stats (#140), split `watch` into `lli.capture` (#141), and split `cli` into `lli.cli` (#142)
- **Streamlined `README.md` provider list** - Listed only verified LLM providers (Anthropic, OpenAI Chat Completions & Responses API, and Google Gemini Antigravity) (#143)

### Fixed

- **Web UI adaptive session & model widths** - Made session and model names adaptive and disallowed hardcoded widths via ESLint (#134)

### Removed

- **Legacy JSONL commands and pipeline** - Removed `lli merge`, `lli split`, `lli resplit`, `lli stats <file.jsonl>`, `src/lli/splitter.py`, `src/lli/resplit.py`, `src/lli/storage.py`, `StreamMerger` file IO, dead `WatchAddon` / `WatchManager.write_record` JSONL fallback paths, and legacy `[storage]` JSONL config options (`output_file`, `pretty_json`, `max_file_size_mb`, `LLI_OUTPUT_FILE`). Use SQLite storage (`~/.lli/lli.db`) with `lli watch`, `lli run`, `lli serve`, `lli stats`, `lli import`, and `lli export` (#136)

## [3.0.1] - 2026-12-09

### Fixed

- **Legacy trace import discovery** - `lli import` now scans legacy default trace directories and supports hyphenated session timestamps (#127)
- **Web UI sidebar session notes** - Included `session_note` in `/api/sessions` so sidebar notes render immediately without waiting for session details (#128)
- **Web UI tooltip layering & favicon** - Portaled hover tooltips to `document.body` to avoid divider overlap (#129) and resized/renamed `cci-icon.png` to `lli-icon.png` for the favicon (#130)
- **Trace-store log wording & Anthropic cache token totals** - Replaced hardcoded `watch mode` wording in `WatchManager` logs with neutral trace-store messages, included Anthropic `cache_read_input_tokens` and `cache_creation_input_tokens` in `total_tokens` across backend and UI, and added a SQLite v2 migration to backfill existing Anthropic sessions (#131)

## [3.0.0] - 2026-12-09

### Breaking Changes

- **Automatic session capture by default (`lli watch`)** - `lli watch` now runs in `session.mode = "auto"` by default, splitting concurrent LLM traffic automatically without pressing `Enter`. Pass `--manual` (or set `session.mode = "manual"`) to use the legacy Enter-to-start/stop capture mode (#116, #118, #121)
- **Single-file SQLite storage (`~/.lli/lli.db`)** - Replaced per-session `session_*` JSON folders on disk with a WAL-mode SQLite database (`lli.db`) stored at `~/.lli/lli.db` across Linux, macOS, and Windows (replacing `./traces/` and OS-specific cache/logs directories). Migrate legacy JSON folders with `lli import ./traces`, or reopen a previous SQLite database with `--db`, `LLI_DB_PATH`, or `storage.db_path` (#119, #121, #124)
- **Default Web UI port changed (`8000` → `48080`)** - Embedded `lli watch` Web UI now defaults to port `48080` (matching `lli serve`) to avoid common port conflicts (#123)
- **Removed legacy Streamlit viewer (`src/lli/app.py`) and `watchdog` dependency** - Use `lli serve` or `lli watch` instead (#125)

### Added

- **Google Gemini API support** - Captures AI Studio (`generativelanguage.googleapis.com`), Vertex AI (`aiplatform.googleapis.com`), and Gemini CLI / Cloud Code Assist (`cloudcode-pa.googleapis.com`) requests and streaming responses with normalized token usage and tool calls (#115)
- **Automatic session detection & `lli resplit`** - Built-in Claude Code rules (`X-Claude-Code-Session-Id` & `metadata.user_id`), conservative wildcard session header detection, custom `[[session.rules]]` / `--session-header`, `previous_response_id` chaining, `--fallback` (`conversation_prefix`, `idle_window`, `unassigned`, `ignore`), idle session reaping (`--idle-timeout`), and `lli resplit` for offline re-splitting of legacy `all_captured_*.jsonl` files (#116, #118, #121)
- **SQLite CLI & storage tooling** - Added `lli import`, `lli export`, `--db`, `--save-raw-chunks` (opt-in `raw_chunks` SSE persistence, disabled by default), `storage.capture_idle`, and SQLite support across `lli stats`, `lli serve`, `lli watch`, and `lli run` (#119)
- **Unified `~/.lli/` config discovery** - `load_config()` now searches `~/.lli/config.{toml,yaml,yml}` between `./lli.*` and `$XDG_CONFIG_HOME/lli/config.*`, with consistent `~` expansion across CLI and storage helpers (#124)
- **Watch startup UX & `--no-ui`** - Redesigned `lli watch` startup panel clearly separating `1. Web UI` (`48080`) and `2. LLM Proxy` (`9090`), added `--ui / --no-ui` headless flag, and hid verbose URL filter lists unless `--debug` is passed (#123)
- **Hermes Agent plugin (`integrations/hermes/`)** - Native `llm-interceptor` plugin for Hermes Agent (`v0.1.0`) recording observer hook payloads (`pre_api_request`, `post_api_request`, `api_request_error`, optional `pre/post_auxiliary_call`) to a plugin-owned SQLite WAL database, serving FastAPI inspection endpoints (`/health`, `/diagnostics`, `/sessions`, `/requests`, `/requests/{id}`, `/stats`, `/data`), rotating `plugin.log` + persisted hook-invocation counters, and bundling a native `@hermes/plugin-sdk` three-column Desktop UI + 24h statusbar chip (#99)

### Changed

- **Streamlined `README.md` & `docs/` guides** - Reorganized `README.md` and extracted detailed references into `docs/` (`https-and-certificates.md`, `capture-modes-and-storage.md`, `cli-reference.md`, `configuration.md`, `troubleshooting.md`) (#122, #124)
- **Web UI empty-state import hint** - `/api/status` now reports `is_default_output_dir` so `EmptyState` suggests `lli import ./traces` for `~/.lli` while preserving custom `-o` directory hints (#125)

### Fixed

- **Auto-session runtime & `lli serve` reliability** - Prevented `in_flight` state leaks on response parse errors, serialized auto-session SQLite deletion through `_write_queue`, and aligned `StaticTracesProvider.watch_mode` with `"auto"` (#120)

- **Hermes Desktop plugin UI layout & scrolling** - Replaced uncompiled Tailwind arbitrary grid/utility classes with explicit inline flex/scroll styles across the three-column layout (collapsible Sessions and Requests panes, independent vertical scrolling, auto-selecting the newest request per session), split `System` and `Tools` into dedicated detail tabs matching `lli` Web UI (`Chat`, `System`, `Tools`, `Usage`, `Raw JSON`), and added an in-UI Diagnostics panel for `plugin.log` and runtime path inspection
- **Hermes Desktop plugin session titles, search, text selection, and truncated preview recovery** - Enriched `/sessions` with Hermes session titles (falling back to the first captured user message), added title/ID search filtering in `SessionList`, enabled `user-select: text` across all inspection tabs so content can be dragged and copied, recovered partial JSON from Hermes `_truncated.preview` blobs into `System` / `Chat` / `Tools` / `Raw JSON`, and surfaced active `HERMES_PLUGIN_PAYLOAD_MAX_CHARS` in Diagnostics
- **Hermes Desktop plugin Chat UI redesign** - Aligned the `Chat` tab with `lli` Web UI semantics adapted for Hermes Agent (`System Configuration` summary bar, `Context History` vs `Model Response` sections, expanded-by-default amber `Tool Call` blocks, emerald `Tool Output`/`Tool Result` cards with tool name badges, violet `Thinking` blocks, and one-click `CopyButton` controls on every message, thinking block, tool output, and individual tool call)
- **Hermes Desktop plugin RequestList UX** - Switched request cards from global database IDs (`#396`) to per-session sequential ordinals (`#1`, `#2`, ... via `session_seq` + `total_count`), replaced the manual "Load older requests" button with automatic infinite scroll, preserved the selected request per session when switching sessions, and hid model names on request cards in favor of sequence number, timestamp, duration, tokens, and `tool_calls` count
- **Hermes Desktop plugin Tool Result chat alignment** - Rendered standalone `role: "tool"` outputs as right-aligned adaptive-width emerald bubbles (`T` avatar, `maxWidth: 86%`) alongside `user` bubbles rather than stretching full width
- **Hermes Desktop plugin Tool Output JSON formatting & hover copy icons** - Automatically pretty-printed valid JSON object/array strings in tool outputs (`role: "tool"` bubbles and inline `ToolResultBlock`s) while leaving plain text untouched, and replaced all always-visible labeled `Copy` buttons across `Chat`, `System`, `Tools`, `Raw JSON`, and `Diagnostics` with quiet icon-only controls revealed on hover/focus with nested bubble scoping
- **Hermes Desktop plugin Resizable panes & Request card overflow fix** - Added drag-and-keyboard resizable split dividers between `Sessions`, `Requests`, and the detail pane (with persisted widths, double-click reset, and container-width clamping), and moved auxiliary task badges such as `title_generation` to the second row of `RequestList` cards with strict `overflow: hidden` / ellipsis rules so long task names never overlap timestamps
- **Hermes Desktop plugin Tool-name Request cards & Chat quick-scroll** - Replaced generic `1 tool` request badges with the model's last invoked tool name (`assistant_tool_name`, stored at record time and lazily backfilled for existing SQLite rows) plus an instant hover popover displaying its formatted arguments (`assistant_tool_args`), and added `↑ Top` / `↓ Bottom` quick-scroll controls to the pinned `RequestDetail` tab bar
- **Hermes Plugin Catalog metadata** - Added `requires_hermes: ">=0.23.4"` to `integrations/hermes/plugin/plugin.yaml` and a dedicated Marketplace `integrations/hermes/plugin/README.md` with installation, configuration, and privacy/security disclosures
- **Hermes Desktop plugin Live session indicator** - Queried Hermes Desktop's `session.active_list` RPC alongside `host.state.busyBySession` / `host.onEvent` to surface active in-progress sessions (`running` spinner, `starting`, and `waiting` approval state) directly in the `Sessions` pane, including brand-new active sessions whose first request is still in flight
- **Hermes Desktop plugin Floating Chat scroll buttons** - Replaced the tab-bar `↑ Top` / `↓ Bottom` text controls with fixed bottom-right floating circular arrow icon buttons scoped to the `Chat` tab (shown when scrollable, disabled when already at top/bottom, matching the original `lli` Web UI)

### Performance

- **Faster `/sessions` loading and scaling** - Replaced `list_sessions(limit=1000)` full-preview scan in `_read_hermes_session_titles` with O(N) primary-key `get_title(sid)` lookups, added `session_titles` SQLite title caching with TTL revalidation, added covering index `idx_req_session_summary` on `requests`, and eliminated the `useHealth` -> `useSessions`/`useRequests` startup waterfall in `InspectorPage`

## [2.10.0] - 2026-09-07

### Added

- **OpenAI Responses API support** - Captures traffic from OpenAI's newer Responses API alongside Chat Completions (#91)
- **`lli run` automated capture** - New non-interactive command that wraps any command (`claude -p`, `codex exec`, ...) with a private ephemeral proxy, injects proxy/CA trust into the child process, auto-processes the session, writes `run_meta.json` (command, label, exit code, duration), and exits with the child's exit code so it composes with scripts and CI (#92)
- **Unified run sessions + standalone `lli serve`** - `lli run` sessions now land directly in the traces root alongside watch-mode sessions; new `lli serve` command runs the web UI as a standalone long-running server (default port 48080) that serves all sessions and picks up new ones automatically (#94)
- **`lli-trace-analysis` agent skill** - Bundled agent skill (`.agents/skills/lli-trace-analysis/`) that teaches coding agents to analyze LLI captures — session summaries with normalized token usage, latency, and tool calls via a zero-dependency `lli_report.py`, per-provider JSON field references, and `lli run` experiment capture — installable with `npx skills add chouzz/llm-interceptor` (#96, #97)

### Security

- **Bearer credential masking** - `Authorization: Bearer ...` values are now masked in full, including tokens containing dots or base64/colon characters that previously leaked fragments into logs (#95)


## [2.9.5] - 2026-07-29

### Fixed

- **Excessive spacing in request list (recurrence)** - Measured request heights are no longer reset when exchange details are lazily merged into the session, which previously caused items to fall back to the estimated row height and re-introduce large gaps between requests (#89)


## [2.9.4] - 2026-07-28

### Fixed

- **Excessive spacing in request list** - Requests list no longer reserves unused vertical space between items; the actual measured height is used instead of clamping to the estimated row height (#87)


## [2.9.3] - 2026-06-02

### Changed

- Updated package version for the next release.
- Updated release changelog.

## [2.9.2] - 2026-04-26

### Security

- **Path traversal vulnerability** - Fixed path traversal in session API endpoints by validating session ID format to prevent directory traversal attacks (#74)

### Changed

- **Pre-compile regex patterns** - Moved API key masking regex patterns to pre-compiled class-level constants for improved performance (#73)


## [2.9.1] - 2026-04-17

### Fixed

- **TypeError on undefined messages** - Safeguarded `exchange.messages.forEach` to prevent crash when messages is undefined (#71)


## [2.9.0] - 2026-04-15

### Added

- **Lazy-load session exchanges** - Session overview now loads exchange data on demand, significantly improving initial load time for sessions with many requests
- **Virtualized request rendering** - Requests list uses binary search-based virtualization for smooth scrolling with large datasets (#68)

### Fixed

- **Request sorting** - Fixed lexicographic sorting bug that caused incorrect order for sessions with 1000+ requests (e.g. showing #2 after #1022 instead of after #1) (#69)
- **README typo** - Corrected IP address typo in documentation (127.0.0.0.1 → 127.0.0.1)
- **Token double-counting** - Fixed total tokens being double-counted when both request and response contain usage metrics
- **Tool name deduplication** - Prevented duplicate tool names in session summaries

### Changed

- Increased sequence ID zero-padding from 3 to 5 digits to support larger sessions


## [2.8.0] - 2026-03-24

### Added

- **Session list sorting preferences** - Allow configuring session list sort order with local storage persistence
- **Failed count tracking** - Added failed request count tracking in session summaries with duration formatting
- **New user friendly messages** - Added friendly welcome messages in Web UI for first-time users

### Fixed

- **Session timestamp stability** - Fixed session timestamp continuously changing issue
- **Workflow default value type** - Corrected default value type for Test PyPI option in GitHub Actions workflow


## [2.7.0] - 2026-03-16

### Added

- **Exclude path support** - Allow configuring exclude paths to ignore specific hosts/URLs from being intercepted

### Changed

- **Development setup** - Improved local development setup flow and removed the deprecated semantic release workflow


## [2.6.1] - 2026-03-12

### Fixed

- **Python wheel contents** - Ensure core Python packages (`lli`, `llm_interceptor`) are correctly included in the built wheel and source distribution


## [2.6.0] - 2026-03-12

### Added

- **Release changelog automation** - Support auto-updating `CHANGELOG.md` when releasing a new version

### Changed

- **Release pipeline** - Improved PyPI release workflow (with follow-up revert to keep the workflow stable)
- **Docs** - Improved installation instructions in README

## [2.5.1] - 2026-03-11

### Fixed

- **pip install Web UI** - Fixed Web UI not working when installing LLI via `pip`
- **UI screenshot asset name** - Renamed `cci-ui-screenshot.png` to `lli-ui-screenshot.png`

## [2.5.0] - 2026-03-10

### Added

- **Tool call timeline** - Implemented tool call timeline visualization in ExchangeDetailsPane
- **Upstream CA certificates** - Added support for configuring upstream CA certificate(s)
- **No-proxy URL ignore** - Added `no_proxy` support to ignore selected URLs from proxying

### Changed

- **Release auth** - Added `GH_TOKEN` environment variable for releases

## [2.4.0] - 2026-02-13

### Added

- **Token usage visualization** - Added token usage chart and summary display in ExchangeDetailsPane for better token consumption tracking
- **Latency analysis** - Integrated recharts for latency visualization and added statistical latency analysis tab
- **Session management enhancements**
  - Added toggle for sessions sort order (ascending/descending by timestamp)
  - Support for deleting sessions from sidebar
- **Token consumption display** - Added token consumption metrics to Requests panel for detailed request analysis
- **Error logging** - Log TLS handshake failures with target host information for better debugging

### Changed

- **Package refactoring** - Renamed `cci` package to `lli` and updated all references for consistency

## [2.3.1] - 2026-01-22

### Added

- **LAN capture mode** - Added `--lan` flag to enable LAN capture mode
- **Semantic release workflow** - Added automated semantic release workflow

### Fixed

- **Session request count attribute** - Track request count per session

## [2.3.0] - 2026-01-12

### Added

- **Watch session start log** - Print a clear session start marker when recording begins in watch mode

## [2.2.1] - 2026-01-06

### Added

- **Configurable UI host/port** - Allow configuring the UI host and port

### Fixed

- **React hooks usage** - Avoid hooks in sessions map to prevent runtime errors

## [2.2.0] - 2026-01-05

### Added

- **Copy buttons** - Added "Copy" functionality to System and Tools interfaces for easier content extraction
- **OS-specific trace directories** - Now uses standard system directories for trace logs (XDG on Linux, Library/Logs on macOS, LocalAppData on Windows)
- **Watch mode for development** - Added auto-rebuild watch mode for UI development

### Fixed

- **Session naming & UI title** - Improved session naming logic and fixed UI title display issues
- **Session leakage & collisions** - Fixed session ID collisions and potential session leakage in watch mode

## [2.1.0] - 2025-12-24

### Added

- **Watch mode cancellation** - Added ability to cancel recording with Ctrl+C
  - Properly handles cleanup when recording is interrupted
  - New test coverage for watch cancel functionality

### Changed

- **Annotation UI improvements**
  - Fixed session annotation: changed button to div for proper group-hover behavior
  - Moved annotation display/editor inside cards for better visual consistency
  - Added blur-to-save functionality for seamless annotation editing
  - Unified styling between sessions and requests panels
  - Added Tooltip for full annotation preview on hover
  - Made annotation cards clickable for editing
- **Icon placement** - Moved app icon from project root to ui/public/ directory

### Fixed

- **Group-hover functionality** - Fixed hover buttons not appearing in session cards
- **Annotation editing** - Clicking outside annotation editor now auto-saves

## [2.0.1] - 2025-12-22

### Changed

- **App icon update** - Updated `lli-icon.png` with transparent rounded corners
  - Replaced white background corners with transparent alpha channel
  - Updated icon to 512×512 PNG format for better visual integration
  - Icon now displays well on both dark and light backgrounds
- **UI screenshot** - Updated `lli-ui-screenshot.png` to reflect latest UI changes

## [2.0.0] - 2025-12-18

### Added

- **LLM Interceptor branding** - Complete rebranding from LLM Interceptor to LLM Interceptor (LLI)
- **Performance optimizations** - Base performance improvements for better efficiency

### Changed

- **Project rename** - Renamed from `lli` to `lli` (LLM Interceptor) across all components
- **CLI command** - Primary command changed from `lli` to `lli`
- **Package name** - Updated package name to `llm-interceptor`
- **Log improvements** - Enhanced log output coloring and deduplication for better readability

---

## [1.4.0] - 2025-12-16

### Added

- **Annotation system** - Add annotation support for sessions and requests
- **UI enhancements**
  - Favicon and custom page title
  - Chat scroll buttons for easier navigation
  - JSON text wrapping toggle in raw view
  - Auto-select newest session on load
  - Sticky tool name header for better context awareness

### Fixed

- **Windows compatibility** - Fixed npm build command execution on Windows using `shell=True`
- **Port conflict detection** - Check if UI port is in use before starting server
- **Data normalization** - Normalize token usage and static file MIME types
- **UI fixes**
  - Fixed system instruction color display
  - Fixed sticky tool header flicker during scroll

### Changed

- **Code organization** - Refactored UI into modular components and hooks
- **CLI improvements** - Centralized Rich Console instance for unified output
- **Better feedback** - CLI now uses `console.status` for improved user feedback
- **OpenAI compatibility** - Normalize OpenAI system content to string format

---

## [1.3.0] - 2025-12-09

### Added

- **React Web UI** - Modern web interface for trace analysis
  - Beautiful dark/light theme with toggle support
  - Session list with timestamp-based sorting
  - Conversation view with system prompts, messages, and tool calls
  - Multiple view tabs: Chat, System, Tools, and Raw JSON
  - Automatic API format detection (Anthropic/OpenAI)
  - Real-time session updates via polling
- **FastAPI server** - Backend API for serving UI and session data
  - RESTful endpoints for sessions and session details
  - Static file serving for bundled React app
- **UI auto-launch** - `lli watch` now automatically starts the UI server (default: enabled)
- **Build script** - `build_ui.py` for building frontend assets

### Changed

- **GitHub Actions** - Updated CI/CD workflows to build frontend UI before packaging
- **Dependencies** - Added `fastapi`, `uvicorn`, `python-multipart`, `watchdog`

---

## [1.2.0] - 2025-12-09

### Added

- **New `watch` command** - Continuous session capture mode for real-time monitoring
  - Automatic session management with timestamped directories
  - Support for custom URL patterns via `--include` option
- **Streamlit app for AI Traffic Inspector** - Web-based UI for traffic analysis
- **Glob pattern support** - URL filtering now supports glob patterns for more flexible matching

### Changed

- **CLI refactoring** - Removed `capture` command and updated subcommands for cleaner interface

---

## [1.1.0] - 2025-11-28

### Added

- **New `split` command** - Split JSONL trace files into individual JSON files for easier analysis
  - Output individual JSON files for each request and response
  - Support for extracting tool_calls from messages
- **Enhanced `merge` command**
  - Added tool_calls extraction support
  - Output separate request and response lines for better organization
- **JSONLWriter improvements**
  - Added file overwrite option for more flexible output handling

### Fixed

- Corrected SSE streaming response capture for more reliable data collection

### Changed

- Improved code formatting and readability throughout the codebase

---

## [1.0.0] - 2025-11-25

### Added

- Initial release (project formerly known as llm-interceptor / LLI)
- **Core Features**
  - MITM proxy server using mitmproxy for traffic interception
  - Support for both streaming (SSE) and non-streaming API responses
  - Automatic API key masking in captured logs
  - JSONL output format for easy analysis
  - Stream merger utility to consolidate streaming chunks

- **CLI Commands**
  - `lli capture` - Start proxy and capture LLM API traffic
  - `lli merge` - Merge streaming response chunks into complete records
  - `lli config` - Display configuration and setup help
  - `lli stats` - Show statistics for captured trace files

- **Supported LLM Providers**
  - Anthropic (api.anthropic.com)
  - OpenAI (api.openai.com)
  - Google (generativelanguage.googleapis.com)
  - Together (api.together.xyz)
  - Groq (api.groq.com)
  - Mistral (api.mistral.ai)
  - Cohere (api.cohere.ai)
  - DeepSeek (api.deepseek.com)
  - Custom providers via `--include` pattern

- **Configuration**
  - TOML/YAML configuration file support
  - Environment variable overrides
  - URL pattern filtering (include/exclude)
  - Sensitive header masking
  - Log rotation support

- **Documentation**
  - Comprehensive README with installation instructions
  - Certificate installation guide for macOS, Linux, and Windows
  - Node.js application configuration (NODE_EXTRA_CA_CERTS)
  - Troubleshooting guide

- **CI/CD**
  - GitHub Actions workflow for CI (test on Ubuntu, macOS, Windows)
  - GitHub Actions workflow for PyPI publishing
  - Support for Python 3.10, 3.11, 3.12

### Technical Details

- Built with Python 3.10+
- Uses mitmproxy for HTTPS interception
- Pydantic for data models and validation
- Click for CLI interface
- Rich for beautiful terminal output
