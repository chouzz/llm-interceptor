# LLM Interceptor UI

A React-based web interface for analyzing captured AI coding tool and LLM API sessions.

## Features

- **Real-time Monitoring**: Automatically detects and displays sessions from `lli watch` and `lli run` (via `lli serve` or the embedded watch UI).
- **Deep Inspection**: View detailed request/response headers, bodies, and latency.
- **Rich Visualization**:
  - **Chat View**: Rendered Markdown conversations with role-based styling.
  - **System Prompt**: Dedicated view for system instructions.
  - **Tool Usage**: Interactive tool call and result visualization.
  - **Raw JSON**: Full access to the underlying request and response payloads.
- **Filter**: Filter requests by System Prompt hash to distinguish different agent personas.
- **Theme**: Light and Dark mode support.

## Usage

This UI is bundled with the `llm-interceptor` Python package (`src/lli/static/`).

1. **Start Watch Mode (with embedded Web UI on port `48080`)**:
   ```bash
   lli watch --include "*example.com*"
   ```

   Or start the standalone viewer without launching a capture proxy:
   ```bash
   lli serve
   ```

   To expose the UI on your network or change its port:
   ```bash
   lli watch --ui-host 0.0.0.0 --ui-port 48080
   # or
   lli serve --host 0.0.0.0 --port 48080
   ```

2. **Open the Dashboard**:
   Open `http://127.0.0.1:48080` in your browser (or the URL printed by the CLI).

3. **Analyze**:
   - Select a session from the sidebar.
   - Click on any request to view its details.
   - Use the tabs (`Chat`, `System`, `Tools`, `JSON`) to explore different aspects of the interaction.

## Development

If you want to modify this UI:

1. Install dependencies:
   ```bash
   cd ui
   npm install
   ```

2. Start the development server:
   ```bash
   npm run dev
   ```

3. Build for production (bundles assets into `src/lli/static/`):
   ```bash
   # From project root
   python3 build_ui.py
   ```
