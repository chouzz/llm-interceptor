// built from desktop-src/ — do not edit by hand

// index.tsx
import {
  PALETTE_AREA,
  ROUTES_AREA,
  SIDEBAR_NAV_AREA,
  STATUSBAR_AREAS,
  host as host4,
  useQueryClient as useQueryClient4
} from "@hermes/plugin-sdk";
import { useEffect as useEffect5 } from "react";

// api.ts
import { host } from "@hermes/plugin-sdk";

// liveSessions.ts
var VALID_STATUSES = /* @__PURE__ */ new Set(["working", "waiting", "starting", "idle"]);
var STATUS_PRIORITY = {
  waiting: 4,
  working: 3,
  starting: 2,
  idle: 1
};
function parseLiveStatus(raw) {
  return typeof raw === "string" && VALID_STATUSES.has(raw) ? raw : "idle";
}
function normalizeActiveSessionList(raw) {
  if (!raw || typeof raw !== "object") return [];
  const list = raw.sessions;
  if (!Array.isArray(list)) return [];
  const out = [];
  for (const item of list) {
    if (!item || typeof item !== "object") continue;
    const rec = item;
    const id = typeof rec.id === "string" ? rec.id.trim() : "";
    const sessionKey = typeof rec.session_key === "string" && rec.session_key.trim() ? rec.session_key.trim() : id;
    if (!id && !sessionKey) continue;
    out.push({
      id: id || sessionKey,
      sessionKey: sessionKey || id,
      status: parseLiveStatus(rec.status),
      title: typeof rec.title === "string" && rec.title.trim() ? rec.title.trim() : void 0,
      model: typeof rec.model === "string" && rec.model.trim() ? rec.model.trim() : void 0,
      lastActive: typeof rec.last_active === "number" && Number.isFinite(rec.last_active) ? rec.last_active : void 0,
      startedAt: typeof rec.started_at === "number" && Number.isFinite(rec.started_at) ? rec.started_at : void 0
    });
  }
  return out;
}
function resolveLiveStatusMap(liveSessions, busyBySession = {}) {
  const statusMap = {};
  for (const live of liveSessions) {
    let effective = live.status;
    if (effective !== "waiting" && busyBySession[live.id] === true) {
      effective = "working";
    }
    const existing = statusMap[live.sessionKey];
    if (!existing || STATUS_PRIORITY[effective] > STATUS_PRIORITY[existing]) {
      statusMap[live.sessionKey] = effective;
    }
  }
  return statusMap;
}
function mergeLiveSessions(dbSessions, liveSessions, statusMap) {
  if (liveSessions.length === 0) return dbSessions;
  const knownIds = new Set(dbSessions.map((s) => s.session_id));
  const seenSynthetic = /* @__PURE__ */ new Set();
  const pendingLive = [];
  for (const live of liveSessions) {
    const key = live.sessionKey;
    if (!key || knownIds.has(key) || seenSynthetic.has(key)) continue;
    const status = statusMap[key] ?? live.status;
    if (status === "idle") continue;
    seenSynthetic.add(key);
    const nowSec = live.lastActive ?? live.startedAt ?? Date.now() / 1e3;
    pendingLive.push({
      session_id: key,
      title: live.title ?? null,
      platform: "desktop",
      models: live.model ? [live.model] : [],
      request_count: null,
      error_count: 0,
      input_tokens: null,
      output_tokens: null,
      first_at: live.startedAt ?? nowSec,
      last_at: nowSec
    });
  }
  if (pendingLive.length === 0) return dbSessions;
  pendingLive.sort((a, b) => (b.last_at || 0) - (a.last_at || 0));
  return [...pendingLive, ...dbSessions];
}

// api.ts
var activeCtx = null;
function bindContext(ctx) {
  activeCtx = ctx;
  return () => {
    if (activeCtx === ctx) {
      activeCtx = null;
    }
  };
}
function getContext() {
  if (!activeCtx) {
    throw new Error("llm-interceptor plugin context is not bound");
  }
  return activeCtx;
}
async function fetchHealth() {
  return getContext().rest("/health");
}
async function fetchDiagnostics(lines = 80) {
  return getContext().rest(`/diagnostics?lines=${lines}`);
}
async function fetchSessions(limit = 200) {
  return getContext().rest(`/sessions?limit=${limit}`);
}
async function fetchLiveSessions() {
  if (typeof host.request !== "function") return [];
  try {
    const payload = await host.request("session.active_list");
    return normalizeActiveSessionList(payload);
  } catch {
    return [];
  }
}
async function fetchRequests(sessionId, filters = {}) {
  const params = new URLSearchParams({ session_id: sessionId });
  if (filters.limit) params.set("limit", String(filters.limit));
  if (filters.beforeId) params.set("before_id", String(filters.beforeId));
  if (filters.status) params.set("status", filters.status);
  if (filters.toolName) params.set("tool_name", filters.toolName);
  if (filters.q?.trim()) params.set("q", filters.q.trim());
  return getContext().rest(`/requests?${params.toString()}`);
}
async function fetchRequestDetail(id) {
  return getContext().rest(`/requests/${id}`);
}
async function fetchStats(window2 = "24h") {
  return getContext().rest(`/stats?window=${window2}`);
}
async function clearData(sessionId) {
  const suffix = sessionId ? `?session_id=${encodeURIComponent(sessionId)}` : "";
  return getContext().rest(`/data${suffix}`, { method: "DELETE" });
}
function formatTokens(n) {
  if (n == null || Number.isNaN(n)) return "\u2014";
  if (n >= 1e6) return `${(n / 1e6).toFixed(1)}M`;
  if (n >= 1e3) return `${(n / 1e3).toFixed(1)}k`;
  return String(n);
}
function formatDuration(ms) {
  if (ms == null || Number.isNaN(ms)) return "\u2014";
  if (ms >= 1e3) return `${(ms / 1e3).toFixed(2)}s`;
  return `${Math.round(ms)}ms`;
}
function formatTimeClock(epochSec) {
  if (epochSec == null || Number.isNaN(epochSec)) return "\u2014";
  return new Date(epochSec * 1e3).toLocaleTimeString([], {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit"
  });
}

// components/InspectorPage.tsx
import { useCallback as useCallback3, useEffect as useEffect3, useMemo as useMemo5, useRef as useRef3, useState as useState7 } from "react";
import { EmptyState as EmptyState7, host as host2, useQueryClient as useQueryClient2 } from "@hermes/plugin-sdk";

// requestFilter.ts
var TOOL_FILTER_PREFIX = "tool:";
function toToolFilterValue(toolName) {
  return `${TOOL_FILTER_PREFIX}${toolName}`;
}
function parseRequestFilter(filter) {
  if (filter === "ok" || filter === "error") {
    return { status: filter };
  }
  if (filter.startsWith(TOOL_FILTER_PREFIX)) {
    const toolName = filter.slice(TOOL_FILTER_PREFIX.length).trim();
    return toolName ? { toolName } : {};
  }
  return {};
}
function reconcileRequestFilter(filter, toolCounts) {
  if (!filter.startsWith(TOOL_FILTER_PREFIX)) {
    return filter;
  }
  const target = filter.slice(TOOL_FILTER_PREFIX.length);
  return toolCounts.some((item) => item.name === target) ? filter : "all";
}

// queries.ts
import { useMutation, useQuery, useQueryClient } from "@hermes/plugin-sdk";
var INSPECTOR_ROOT_KEY = ["llm-interceptor"];
var queryKeys = {
  health: () => ["llm-interceptor", "health"],
  diagnostics: (lines) => ["llm-interceptor", "diagnostics", lines],
  sessions: () => ["llm-interceptor", "sessions"],
  liveSessions: () => ["llm-interceptor", "live-sessions"],
  requests: (sessionId, filters) => ["llm-interceptor", "requests", sessionId, filters],
  request: (id) => ["llm-interceptor", "request", id],
  stats: (window2) => ["llm-interceptor", "stats", window2]
};
function invalidateInspectorQueries(queryClient) {
  void queryClient.invalidateQueries({ queryKey: INSPECTOR_ROOT_KEY });
}
function useHealth() {
  return useQuery({
    queryKey: queryKeys.health(),
    queryFn: fetchHealth,
    refetchInterval: 15e3
  });
}
function useDiagnostics(enabled = true, lines = 80) {
  return useQuery({
    queryKey: queryKeys.diagnostics(lines),
    queryFn: () => fetchDiagnostics(lines),
    enabled,
    refetchInterval: 1e4
  });
}
function useSessions(enabled = true) {
  return useQuery({
    queryKey: queryKeys.sessions(),
    queryFn: () => fetchSessions(200),
    enabled,
    refetchInterval: 5e3
  });
}
function useLiveSessions(enabled = true) {
  return useQuery({
    queryKey: queryKeys.liveSessions(),
    queryFn: fetchLiveSessions,
    enabled,
    refetchInterval: 2500
  });
}
function useRequests(sessionId, filters, enabled = true) {
  return useQuery({
    queryKey: queryKeys.requests(sessionId ?? "", filters),
    queryFn: () => fetchRequests(sessionId, filters),
    enabled: Boolean(enabled && sessionId),
    refetchInterval: filters.beforeId ? false : 5e3
  });
}
function useRequestDetail(id) {
  return useQuery({
    queryKey: queryKeys.request(id ?? 0),
    queryFn: () => fetchRequestDetail(id),
    enabled: id != null,
    refetchInterval: 5e3
  });
}
function useStats(window2 = "24h", enabled = true) {
  return useQuery({
    queryKey: queryKeys.stats(window2),
    queryFn: () => fetchStats(window2),
    enabled,
    refetchInterval: 15e3
  });
}
function useClearData() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (sessionId) => clearData(sessionId),
    onSuccess: () => {
      invalidateInspectorQueries(qc);
    }
  });
}

// components/DiagnosticsView.tsx
import { Badge, Button, EmptyState, Skeleton, StatusDot } from "@hermes/plugin-sdk";

// components/HoverCopyButton.tsx
import { CopyButton } from "@hermes/plugin-sdk";
import { jsx } from "react/jsx-runtime";
function HoverCopyButton({
  text,
  label = "Copy",
  alwaysVisible = false
}) {
  return /* @__PURE__ */ jsx("span", { className: alwaysVisible ? "lli-copy-inline" : "lli-copy-target", children: /* @__PURE__ */ jsx(CopyButton, { text, label, appearance: "icon" }) });
}

// components/styles.ts
var STYLE_ELEMENT_ID = "llm-interceptor-plugin-styles";
var PLUGIN_CSS = `
.lli-scroll {
  scrollbar-width: thin;
  scrollbar-color: var(--ui-stroke-secondary, rgba(128, 128, 128, 0.35)) transparent;
}
.lli-scroll::-webkit-scrollbar {
  width: 6px;
  height: 6px;
}
.lli-scroll::-webkit-scrollbar-track {
  background: transparent;
}
.lli-scroll::-webkit-scrollbar-thumb {
  background-color: var(--ui-stroke-secondary, rgba(128, 128, 128, 0.35));
  border-radius: 9999px;
}
.lli-scroll::-webkit-scrollbar-thumb:hover {
  background-color: var(--ui-text-tertiary, rgba(128, 128, 128, 0.55));
}
.lli-row {
  transition: background-color 120ms ease, border-color 120ms ease;
}
.lli-row:hover {
  background-color: var(--chrome-action-hover, rgba(128, 128, 128, 0.08)) !important;
}
/* Hermes Desktop sets user-select: none globally; opt plugin content back in */
.lli-selectable,
.lli-selectable * {
  user-select: text !important;
  -webkit-user-select: text !important;
}
.lli-nosel,
.lli-nosel * {
  user-select: none !important;
  -webkit-user-select: none !important;
}
.lli-copy-target {
  opacity: 0;
  flex-shrink: 0;
  transition: opacity 120ms ease;
}
.lli-copy-inline {
  flex-shrink: 0;
}
.lli-copy-scope:hover .lli-copy-target,
.lli-copy-scope:focus-within .lli-copy-target,
.lli-copy-target:focus-within {
  opacity: 1;
}
.lli-copy-bubble:hover > .lli-copy-bubble-header > .lli-copy-target,
.lli-copy-bubble:focus-within > .lli-copy-bubble-header > .lli-copy-target {
  opacity: 1;
}
.lli-copy-bubble:has(.lli-copy-scope:hover) > .lli-copy-bubble-header > .lli-copy-target:not(:focus-within) {
  opacity: 0;
}
@media (hover: none) {
  .lli-copy-target {
    opacity: 0.85;
  }
}
.lli-resizer {
  position: relative;
  width: 1px;
  flex-shrink: 0;
  background-color: var(--ui-stroke-secondary);
  transition: background-color 120ms ease;
}
.lli-resizer-hit {
  position: absolute;
  top: 0;
  bottom: 0;
  left: -3px;
  width: 7px;
  cursor: col-resize;
  z-index: 10;
  touch-action: none;
}
.lli-resizer:hover,
.lli-resizer:focus-visible,
.lli-resizer[data-dragging='true'] {
  width: 2px;
  background-color: var(--ui-accent, #3b82f6);
  outline: none;
}
.lli-scroll-fab {
  width: 34px;
  height: 34px;
  border-radius: 9999px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border: 1px solid var(--ui-stroke-primary, var(--ui-stroke-secondary));
  background-color: var(--ui-bg-secondary, var(--ui-bg-primary));
  color: var(--ui-text-secondary);
  box-shadow: 0 4px 12px rgba(0, 0, 0, 0.22);
  cursor: pointer;
  transition: transform 140ms ease, background-color 140ms ease, color 140ms ease, opacity 140ms ease;
}
.lli-scroll-fab:hover:not(:disabled) {
  background-color: var(--ui-bg-quaternary, var(--chrome-action-hover));
  color: var(--ui-text-primary);
  border-color: var(--ui-accent, var(--ui-stroke-primary));
  transform: translateY(-2px);
}
.lli-scroll-fab-down:hover:not(:disabled) {
  transform: translateY(2px);
}
.lli-scroll-fab:focus-visible {
  outline: 2px solid var(--ui-accent, #3b82f6);
  outline-offset: 2px;
}
.lli-scroll-fab:disabled {
  opacity: 0.38;
  cursor: not-allowed;
  box-shadow: none;
}
`;
function ensureInspectorStyles() {
  if (typeof document === "undefined") return;
  if (document.getElementById(STYLE_ELEMENT_ID)) return;
  const style = document.createElement("style");
  style.id = STYLE_ELEMENT_ID;
  style.textContent = PLUGIN_CSS;
  document.head.appendChild(style);
}
var PANE_COLUMN_STYLE = {
  display: "flex",
  flexDirection: "column",
  height: "100%",
  minHeight: 0,
  minWidth: 0,
  overflow: "hidden"
};
var PANE_HEADER_STYLE = {
  display: "flex",
  alignItems: "center",
  justifyContent: "space-between",
  gap: 6,
  padding: "8px 10px",
  borderBottom: "1px solid var(--ui-stroke-secondary)",
  flexShrink: 0
};
var PANE_SCROLL_BODY_STYLE = {
  flex: 1,
  minHeight: 0,
  overflowY: "auto",
  overflowX: "hidden"
};
var COLLAPSED_PANE_STYLE = {
  display: "flex",
  flexDirection: "column",
  alignItems: "center",
  justifyContent: "space-between",
  width: 36,
  flexShrink: 0,
  height: "100%",
  minHeight: 0,
  padding: "8px 4px",
  borderRight: "1px solid var(--ui-stroke-secondary)",
  backgroundColor: "var(--ui-bg-secondary, transparent)"
};
var CARD_BOX_STYLE = {
  borderRadius: 6,
  border: "1px solid var(--ui-stroke-secondary)",
  padding: 10
};

// components/DiagnosticsView.tsx
import { jsx as jsx2, jsxs } from "react/jsx-runtime";
function formatBytes(bytes) {
  if (bytes == null || Number.isNaN(bytes)) return "\u2014";
  if (bytes >= 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
  if (bytes >= 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${bytes} B`;
}
function DiagnosticsView({ onClose }) {
  const { data, isLoading, isFetching, error, refetch } = useDiagnostics(true, 100);
  const reportText = data ? JSON.stringify(data, null, 2) : "";
  const health = data?.health;
  const hookEntries = health?.hook_counts ? Object.entries(health.hook_counts) : [];
  return /* @__PURE__ */ jsxs("div", { style: PANE_COLUMN_STYLE, children: [
    /* @__PURE__ */ jsxs("div", { style: PANE_HEADER_STYLE, children: [
      /* @__PURE__ */ jsxs("div", { style: { display: "flex", alignItems: "center", gap: 8, minWidth: 0 }, children: [
        /* @__PURE__ */ jsx2(StatusDot, { tone: health?.ok ? health.last_error ? "warn" : "good" : "bad" }),
        /* @__PURE__ */ jsx2("span", { style: { fontSize: 12, fontWeight: 600, color: "var(--ui-text-primary)" }, children: "Plugin Diagnostics" }),
        health?.version && /* @__PURE__ */ jsxs(Badge, { variant: "muted", size: "xs", children: [
          "v",
          health.version
        ] })
      ] }),
      /* @__PURE__ */ jsxs("div", { style: { display: "flex", alignItems: "center", gap: 6 }, children: [
        data && /* @__PURE__ */ jsx2(HoverCopyButton, { text: reportText, label: "Copy diagnostic report", alwaysVisible: true }),
        /* @__PURE__ */ jsx2(Button, { variant: "outline", size: "xs", disabled: isFetching, onClick: () => void refetch(), children: isFetching ? "Refreshing..." : "Refresh" }),
        onClose && /* @__PURE__ */ jsx2(Button, { variant: "ghost", size: "xs", onClick: onClose, children: "Back to Request" })
      ] })
    ] }),
    /* @__PURE__ */ jsxs("div", { className: "lli-scroll", style: { ...PANE_SCROLL_BODY_STYLE, padding: 12 }, children: [
      isLoading && /* @__PURE__ */ jsxs("div", { style: { display: "flex", flexDirection: "column", gap: 10 }, children: [
        /* @__PURE__ */ jsx2(Skeleton, { className: "h-16 w-full" }),
        /* @__PURE__ */ jsx2(Skeleton, { className: "h-24 w-full" }),
        /* @__PURE__ */ jsx2(Skeleton, { className: "h-48 w-full" })
      ] }),
      !isLoading && (error || !data || !health) && /* @__PURE__ */ jsx2(
        EmptyState,
        {
          title: "Diagnostics unavailable",
          description: "Could not load /diagnostics from the Hermes plugin API."
        }
      ),
      !isLoading && health && data && /* @__PURE__ */ jsxs("div", { style: { display: "flex", flexDirection: "column", gap: 12, fontSize: 12 }, children: [
        health.last_error && /* @__PURE__ */ jsxs(
          "div",
          {
            style: {
              borderRadius: 6,
              border: "1px solid rgba(239, 68, 68, 0.45)",
              backgroundColor: "rgba(239, 68, 68, 0.08)",
              padding: "8px 10px"
            },
            children: [
              /* @__PURE__ */ jsx2("div", { style: { fontWeight: 600, color: "#ef4444", marginBottom: 4 }, children: "Last Recorded Error" }),
              /* @__PURE__ */ jsx2(
                "div",
                {
                  style: {
                    fontFamily: "var(--font-mono, ui-monospace, SFMono-Regular, Menlo, monospace)",
                    fontSize: 11,
                    overflowWrap: "anywhere",
                    color: "var(--ui-text-primary)"
                  },
                  children: health.last_error
                }
              )
            ]
          }
        ),
        /* @__PURE__ */ jsxs(
          "div",
          {
            style: {
              display: "grid",
              gridTemplateColumns: "repeat(4, minmax(0, 1fr))",
              gap: 8
            },
            children: [
              /* @__PURE__ */ jsxs("div", { style: CARD_BOX_STYLE, children: [
                /* @__PURE__ */ jsx2("div", { style: { fontSize: 11, color: "var(--ui-text-tertiary)" }, children: "Rows" }),
                /* @__PURE__ */ jsx2("div", { style: { marginTop: 2, fontSize: 14, fontWeight: 600 }, children: health.rows })
              ] }),
              /* @__PURE__ */ jsxs("div", { style: CARD_BOX_STYLE, children: [
                /* @__PURE__ */ jsx2("div", { style: { fontSize: 11, color: "var(--ui-text-tertiary)" }, children: "DB Size" }),
                /* @__PURE__ */ jsx2("div", { style: { marginTop: 2, fontSize: 14, fontWeight: 600 }, children: formatBytes(health.db_bytes) })
              ] }),
              /* @__PURE__ */ jsxs("div", { style: CARD_BOX_STYLE, children: [
                /* @__PURE__ */ jsx2("div", { style: { fontSize: 11, color: "var(--ui-text-tertiary)" }, children: "Dropped" }),
                /* @__PURE__ */ jsxs("div", { style: { marginTop: 2, fontSize: 14, fontWeight: 600 }, children: [
                  health.dropped_pending,
                  " / ",
                  health.dropped_rows
                ] })
              ] }),
              /* @__PURE__ */ jsxs("div", { style: CARD_BOX_STYLE, children: [
                /* @__PURE__ */ jsx2("div", { style: { fontSize: 11, color: "var(--ui-text-tertiary)" }, children: "API PID" }),
                /* @__PURE__ */ jsx2("div", { style: { marginTop: 2, fontSize: 14, fontWeight: 600 }, children: health.pid ?? "\u2014" })
              ] })
            ]
          }
        ),
        /* @__PURE__ */ jsxs("div", { style: CARD_BOX_STYLE, children: [
          /* @__PURE__ */ jsx2("div", { style: { fontWeight: 600, marginBottom: 8, color: "var(--ui-text-primary)" }, children: "Runtime Paths" }),
          /* @__PURE__ */ jsx2("div", { style: { display: "flex", flexDirection: "column", gap: 6, fontSize: 11 }, children: [
            ["Data Dir", health.data_dir],
            ["SQLite DB", health.db_path],
            ["Log File", health.log_path],
            ["Payload Cap", health.payload_max_chars ?? "50000 (default)"]
          ].map(([label, value]) => /* @__PURE__ */ jsxs(
            "div",
            {
              className: "lli-copy-scope",
              style: {
                display: "flex",
                alignItems: "center",
                justifyContent: "space-between",
                gap: 8
              },
              children: [
                /* @__PURE__ */ jsx2("span", { style: { color: "var(--ui-text-tertiary)", width: 76, flexShrink: 0 }, children: label }),
                /* @__PURE__ */ jsx2(
                  "span",
                  {
                    style: {
                      flex: 1,
                      minWidth: 0,
                      fontFamily: "var(--font-mono, ui-monospace, SFMono-Regular, Menlo, monospace)",
                      overflowWrap: "anywhere",
                      color: "var(--ui-text-primary)"
                    },
                    children: value ?? "\u2014"
                  }
                ),
                value && /* @__PURE__ */ jsx2(HoverCopyButton, { text: value, label: `Copy ${String(label)}` })
              ]
            },
            String(label)
          )) })
        ] }),
        hookEntries.length > 0 && /* @__PURE__ */ jsxs("div", { style: CARD_BOX_STYLE, children: [
          /* @__PURE__ */ jsx2("div", { style: { fontWeight: 600, marginBottom: 8, color: "var(--ui-text-primary)" }, children: "Hook Counters (persisted across processes)" }),
          /* @__PURE__ */ jsx2("div", { style: { display: "flex", flexWrap: "wrap", gap: 6 }, children: hookEntries.map(([name, count]) => /* @__PURE__ */ jsxs(Badge, { variant: count > 0 ? "default" : "muted", size: "xs", children: [
            name,
            ": ",
            count
          ] }, name)) })
        ] }),
        /* @__PURE__ */ jsxs("div", { className: "lli-copy-scope", style: CARD_BOX_STYLE, children: [
          /* @__PURE__ */ jsxs(
            "div",
            {
              style: {
                display: "flex",
                alignItems: "center",
                justifyContent: "space-between",
                marginBottom: 8
              },
              children: [
                /* @__PURE__ */ jsxs("span", { style: { fontWeight: 600, color: "var(--ui-text-primary)" }, children: [
                  "plugin.log (last ",
                  data.log_tail.length,
                  " lines)"
                ] }),
                data.log_tail.length > 0 && /* @__PURE__ */ jsx2(HoverCopyButton, { text: data.log_tail.join("\n"), label: "Copy log" })
              ]
            }
          ),
          data.log_tail.length === 0 ? /* @__PURE__ */ jsx2("div", { style: { fontSize: 11, color: "var(--ui-text-tertiary)" }, children: "Log file is empty or has not been created yet." }) : /* @__PURE__ */ jsx2(
            "pre",
            {
              className: "lli-scroll",
              style: {
                margin: 0,
                maxHeight: 280,
                overflowY: "auto",
                overflowX: "auto",
                padding: 8,
                borderRadius: 4,
                border: "1px solid var(--ui-stroke-secondary)",
                backgroundColor: "var(--ui-bg-quaternary, rgba(128,128,128,0.08))",
                fontFamily: "var(--font-mono, ui-monospace, SFMono-Regular, Menlo, monospace)",
                fontSize: 11,
                lineHeight: 1.45,
                color: "var(--ui-text-secondary)"
              },
              children: data.log_tail.join("\n")
            }
          )
        ] })
      ] })
    ] })
  ] });
}

// components/RequestDetail.tsx
import { useCallback, useEffect, useMemo as useMemo3, useRef, useState as useState4 } from "react";
import {
  Badge as Badge6,
  EmptyState as EmptyState5,
  Skeleton as Skeleton2,
  StatusDot as StatusDot2,
  Tabs,
  TabsList,
  TabsTrigger
} from "@hermes/plugin-sdk";

// normalize.ts
function isRecord(value) {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}
function stringifyContent(value) {
  if (typeof value === "string") return value;
  if (value == null) return "";
  try {
    return JSON.stringify(value, null, 2);
  } catch {
    return String(value);
  }
}
function safeParseJson(raw) {
  if (typeof raw !== "string") return raw;
  try {
    return JSON.parse(raw);
  } catch {
    return raw;
  }
}
function stripTrailingBrokenEscape(strPrefix) {
  let backslashes = 0;
  for (let i = strPrefix.length - 1; i >= 0 && strPrefix[i] === "\\"; i--) {
    backslashes++;
  }
  let out = backslashes % 2 === 1 ? strPrefix.slice(0, -1) : strPrefix;
  const uMatch = out.match(/\\u[0-9a-fA-F]{0,3}$/);
  if (uMatch && uMatch.index !== void 0) {
    let prevBs = 0;
    for (let i = uMatch.index - 1; i >= 0 && out[i] === "\\"; i--) {
      prevBs++;
    }
    if (prevBs % 2 === 0) {
      out = out.slice(0, uMatch.index);
    }
  }
  return out;
}
function recoverTruncatedJson(preview) {
  const trimmedStart = preview.trimStart();
  if (!trimmedStart || trimmedStart[0] !== "{" && trimmedStart[0] !== "[") {
    return null;
  }
  try {
    return JSON.parse(trimmedStart);
  } catch {
  }
  const stack = [];
  let i = 0;
  const n = trimmedStart.length;
  let inString = false;
  let escaped = false;
  let strStart = -1;
  const markValueDone = (posAfter) => {
    const top2 = stack[stack.length - 1];
    if (top2) {
      top2.stage = "comma_or_end";
      top2.lastContainerEdge = posAfter;
    }
  };
  while (i < n) {
    const ch = trimmedStart[i];
    if (inString) {
      if (escaped) {
        escaped = false;
        i++;
        continue;
      }
      if (ch === "\\") {
        escaped = true;
        i++;
        continue;
      }
      if (ch === '"') {
        inString = false;
        const top2 = stack[stack.length - 1];
        if (top2 && (top2.stage === "key_or_end" || top2.stage === "key")) {
          top2.stage = "colon";
        } else {
          markValueDone(i + 1);
        }
      }
      i++;
      continue;
    }
    if (ch === " " || ch === "	" || ch === "\n" || ch === "\r") {
      i++;
      continue;
    }
    if (ch === '"') {
      inString = true;
      strStart = i;
      i++;
      continue;
    }
    if (ch === "{") {
      stack.push({ kind: "{", stage: "key_or_end", lastContainerEdge: i + 1 });
      i++;
      continue;
    }
    if (ch === "[") {
      stack.push({ kind: "[", stage: "value_or_end", lastContainerEdge: i + 1 });
      i++;
      continue;
    }
    if (ch === "}" || ch === "]") {
      stack.pop();
      markValueDone(i + 1);
      i++;
      continue;
    }
    if (ch === ":") {
      const top2 = stack[stack.length - 1];
      if (top2 && top2.kind === "{") {
        top2.stage = "value";
      }
      i++;
      continue;
    }
    if (ch === ",") {
      const top2 = stack[stack.length - 1];
      if (top2) {
        top2.stage = top2.kind === "{" ? "key" : "value";
        top2.lastContainerEdge = i;
      }
      i++;
      continue;
    }
    const primStart = i;
    while (i < n && !" 	\n\r,]}:{}".includes(trimmedStart[i])) {
      i++;
    }
    if (i < n) {
      markValueDone(i);
    } else {
      const rawPrim = trimmedStart.slice(primStart);
      const isCompleteNumber = /^-?(0|[1-9]\d*)(\.\d+)?([eE][+-]?\d+)?$/.test(rawPrim);
      const isCompleteKeyword = rawPrim === "true" || rawPrim === "false" || rawPrim === "null";
      const prefix = trimmedStart.slice(0, primStart);
      let repaired = isCompleteNumber || isCompleteKeyword ? trimmedStart : `${prefix}null`;
      for (let sIdx = stack.length - 1; sIdx >= 0; sIdx--) {
        repaired += stack[sIdx].kind === "{" ? "}" : "]";
      }
      try {
        return JSON.parse(repaired);
      } catch {
        return null;
      }
    }
  }
  let out = trimmedStart;
  const top = stack[stack.length - 1];
  if (inString) {
    if (top && (top.stage === "key_or_end" || top.stage === "key")) {
      out = trimmedStart.slice(0, Math.min(strStart, top.lastContainerEdge));
      if (out.endsWith(",")) out = out.slice(0, -1);
    } else {
      out = stripTrailingBrokenEscape(trimmedStart) + '"';
    }
  } else if (top) {
    if (top.stage === "colon") {
      out += ": null";
    } else if (top.stage === "value") {
      if (top.kind === "{") {
        out += "null";
      } else {
        out = trimmedStart.slice(0, top.lastContainerEdge);
      }
    } else if (top.stage === "key") {
      out = trimmedStart.slice(0, top.lastContainerEdge);
    }
  }
  for (let sIdx = stack.length - 1; sIdx >= 0; sIdx--) {
    out += stack[sIdx].kind === "{" ? "}" : "]";
  }
  try {
    return JSON.parse(out);
  } catch {
    return null;
  }
}
function extractBody(requestJson) {
  if (!isRecord(requestJson)) return { body: null, truncated: false, previewRecovered: false };
  const unwrapTruncated = (node) => {
    if (typeof node.preview === "string") {
      const recovered = recoverTruncatedJson(node.preview);
      if (isRecord(recovered)) {
        if (isRecord(recovered.body)) {
          return { body: recovered.body, previewRecovered: true };
        }
        return { body: recovered, previewRecovered: true };
      }
    }
    return { body: null, previewRecovered: false };
  };
  if (requestJson._truncated === true) {
    return { truncated: true, ...unwrapTruncated(requestJson) };
  }
  if (isRecord(requestJson.body)) {
    if (requestJson.body._truncated === true) {
      return { truncated: true, ...unwrapTruncated(requestJson.body) };
    }
    return { body: requestJson.body, truncated: false, previewRecovered: false };
  }
  return { body: requestJson, truncated: false, previewRecovered: false };
}
function parseContentBlocks(rawContent) {
  if (typeof rawContent === "string") {
    return { text: rawContent, thinking: "", toolCalls: [], toolResults: [] };
  }
  if (!Array.isArray(rawContent)) {
    return { text: stringifyContent(rawContent), thinking: "", toolCalls: [], toolResults: [] };
  }
  const textParts = [];
  const thinkingParts = [];
  const toolCalls = [];
  const toolResults = [];
  for (const part of rawContent) {
    if (typeof part === "string") {
      textParts.push(part);
      continue;
    }
    if (!isRecord(part)) continue;
    const type = typeof part.type === "string" ? part.type : "";
    if (type === "text" || type === "input_text" || type === "output_text") {
      if (typeof part.text === "string") textParts.push(part.text);
    } else if (type === "thinking" && typeof part.thinking === "string") {
      thinkingParts.push(part.thinking);
    } else if (type === "tool_use") {
      toolCalls.push({
        id: typeof part.id === "string" ? part.id : void 0,
        name: typeof part.name === "string" ? part.name : "tool",
        args: part.input ?? {}
      });
    } else if (type === "tool_result") {
      toolResults.push({
        toolUseId: typeof part.tool_use_id === "string" ? part.tool_use_id : void 0,
        content: stringifyContent(part.content),
        isError: Boolean(part.is_error)
      });
    } else if (type === "image_url" || type === "image") {
      textParts.push("[image]");
    } else if (typeof part.text === "string") {
      textParts.push(part.text);
    } else {
      textParts.push(stringifyContent(part));
    }
  }
  return {
    text: textParts.join("\n").trim(),
    thinking: thinkingParts.join("\n\n").trim(),
    toolCalls,
    toolResults
  };
}
function parseOpenAiToolCalls(rawToolCalls) {
  if (!Array.isArray(rawToolCalls)) return [];
  const out = [];
  for (const tc of rawToolCalls) {
    if (!isRecord(tc)) continue;
    const fn = isRecord(tc.function) ? tc.function : null;
    const name = fn && typeof fn.name === "string" && fn.name || (typeof tc.name === "string" ? tc.name : "tool");
    const rawArgs = fn ? fn.arguments : tc.arguments ?? tc.input;
    out.push({
      id: typeof tc.id === "string" ? tc.id : void 0,
      name,
      args: safeParseJson(rawArgs)
    });
  }
  return out;
}
function normalizeWireMessage(raw, source) {
  if (!isRecord(raw)) return null;
  const itemType = typeof raw.type === "string" ? raw.type : "";
  if (itemType === "function_call") {
    return {
      role: "assistant",
      text: "",
      toolCalls: [
        {
          id: typeof raw.call_id === "string" ? raw.call_id : void 0,
          name: typeof raw.name === "string" ? raw.name : "tool",
          args: safeParseJson(raw.arguments)
        }
      ],
      source
    };
  }
  if (itemType === "function_call_output") {
    return {
      role: "tool",
      text: stringifyContent(raw.output),
      toolCallId: typeof raw.call_id === "string" ? raw.call_id : void 0,
      toolName: typeof raw.name === "string" && raw.name ? raw.name : void 0,
      source
    };
  }
  if (itemType === "reasoning") {
    const summaryParts = [];
    if (Array.isArray(raw.summary)) {
      for (const entry of raw.summary) {
        if (typeof entry === "string" && entry.trim()) {
          summaryParts.push(entry.trim());
        } else if (isRecord(entry) && typeof entry.text === "string" && entry.text.trim()) {
          summaryParts.push(entry.text.trim());
        }
      }
    } else if (typeof raw.summary === "string" && raw.summary.trim()) {
      summaryParts.push(raw.summary.trim());
    }
    const contentBlocks = parseContentBlocks(raw.content);
    const thinking2 = summaryParts.join("\n\n").trim() || contentBlocks.thinking || contentBlocks.text || (typeof raw.text === "string" ? raw.text.trim() : "");
    if (!thinking2) return null;
    return {
      role: "assistant",
      text: "",
      thinking: thinking2,
      source
    };
  }
  const rawRole = typeof raw.role === "string" ? raw.role : itemType === "message" ? "assistant" : "";
  if (!rawRole) return null;
  const role = rawRole === "system" || rawRole === "developer" || rawRole === "user" || rawRole === "assistant" || rawRole === "tool" ? rawRole : "assistant";
  const blocks = parseContentBlocks(raw.content);
  const openAiCalls = parseOpenAiToolCalls(raw.tool_calls);
  const toolCalls = [...blocks.toolCalls, ...openAiCalls];
  const thinking = blocks.thinking || (typeof raw.reasoning_content === "string" ? raw.reasoning_content : "") || (typeof raw.reasoning === "string" ? raw.reasoning : "");
  return {
    role,
    text: blocks.text,
    thinking: thinking || void 0,
    toolCalls: toolCalls.length > 0 ? toolCalls : void 0,
    toolResults: blocks.toolResults.length > 0 ? blocks.toolResults : void 0,
    toolCallId: typeof raw.tool_call_id === "string" ? raw.tool_call_id : void 0,
    toolName: typeof raw.name === "string" && raw.name ? raw.name : void 0,
    source
  };
}
function formatToolCallArgs(args) {
  if (typeof args === "string") return args;
  try {
    return JSON.stringify(args ?? {}, null, 2);
  } catch {
    return String(args);
  }
}
function prettyPrintValidJson(trimmed) {
  let out = "";
  let indent = 0;
  let i = 0;
  const n = trimmed.length;
  while (i < n) {
    const ch = trimmed[i];
    if (ch === " " || ch === "	" || ch === "\n" || ch === "\r") {
      i++;
      continue;
    }
    if (ch === '"') {
      const start2 = i++;
      while (i < n) {
        if (trimmed[i] === "\\") {
          i += 2;
        } else if (trimmed[i] === '"') {
          i++;
          break;
        } else {
          i++;
        }
      }
      out += trimmed.slice(start2, i);
      continue;
    }
    if (ch === "{" || ch === "[") {
      let j = i + 1;
      while (j < n && (trimmed[j] === " " || trimmed[j] === "	" || trimmed[j] === "\n" || trimmed[j] === "\r")) {
        j++;
      }
      const closer = ch === "{" ? "}" : "]";
      if (j < n && trimmed[j] === closer) {
        out += ch + closer;
        i = j + 1;
      } else {
        indent++;
        out += `${ch}
${"  ".repeat(indent)}`;
        i++;
      }
      continue;
    }
    if (ch === "}" || ch === "]") {
      indent = Math.max(0, indent - 1);
      out += `
${"  ".repeat(indent)}${ch}`;
      i++;
      continue;
    }
    if (ch === ":") {
      out += ": ";
      i++;
      continue;
    }
    if (ch === ",") {
      out += `,
${"  ".repeat(indent)}`;
      i++;
      continue;
    }
    const start = i;
    while (i < n && !' 	\n\r{}[],:"'.includes(trimmed[i])) {
      i++;
    }
    out += trimmed.slice(start, i);
  }
  return out;
}
function formatToolOutput(content) {
  const trimmed = content.trim();
  if (!trimmed || trimmed[0] !== "{" && trimmed[0] !== "[") {
    return content;
  }
  try {
    const parsed = JSON.parse(trimmed);
    if (parsed !== null && typeof parsed === "object") {
      return prettyPrintValidJson(trimmed);
    }
  } catch {
  }
  return content;
}
function formatToolCallForCopy(tc) {
  const header = tc.id ? `[Tool Call: ${tc.name} (${tc.id})]` : `[Tool Call: ${tc.name}]`;
  return `${header}
${formatToolCallArgs(tc.args)}`;
}
function formatMessageForCopy(msg) {
  const sections = [];
  if (msg.text.trim()) {
    sections.push(msg.role === "tool" ? formatToolOutput(msg.text) : msg.text);
  }
  if (msg.toolCalls && msg.toolCalls.length > 0) {
    sections.push(msg.toolCalls.map(formatToolCallForCopy).join("\n\n"));
  }
  if (msg.toolResults && msg.toolResults.length > 0) {
    sections.push(
      msg.toolResults.map((tr) => {
        const label = tr.toolUseId ? `[Tool Result: ${tr.toolUseId}]` : "[Tool Result]";
        return `${label}
${formatToolOutput(tr.content)}`;
      }).join("\n\n")
    );
  }
  if (sections.length === 0 && msg.thinking?.trim()) {
    sections.push(msg.thinking);
  }
  return sections.join("\n\n");
}
function extractResponseInfo(responseJson) {
  if (!isRecord(responseJson)) {
    return { message: null, responseTruncated: false, responsePreviewRecovered: false };
  }
  if (isRecord(responseJson._hermes_observer_assistant)) {
    return {
      message: normalizeWireMessage(
        { role: "assistant", ...responseJson._hermes_observer_assistant },
        "response"
      ),
      responseTruncated: false,
      responsePreviewRecovered: false
    };
  }
  if (responseJson._truncated === true) {
    if (typeof responseJson.preview === "string") {
      const recovered = recoverTruncatedJson(responseJson.preview);
      if (isRecord(recovered)) {
        const inner = extractResponseInfo(recovered);
        return {
          message: inner.message,
          responseTruncated: true,
          responsePreviewRecovered: inner.message !== null
        };
      }
    }
    return { message: null, responseTruncated: true, responsePreviewRecovered: false };
  }
  if (isRecord(responseJson.assistant_message)) {
    return {
      message: normalizeWireMessage(
        { role: "assistant", ...responseJson.assistant_message },
        "response"
      ),
      responseTruncated: false,
      responsePreviewRecovered: false
    };
  }
  if (Array.isArray(responseJson.choices) && isRecord(responseJson.choices[0])) {
    const msg = responseJson.choices[0].message;
    if (isRecord(msg)) {
      return {
        message: normalizeWireMessage(msg, "response"),
        responseTruncated: false,
        responsePreviewRecovered: false
      };
    }
  }
  if (Array.isArray(responseJson.content)) {
    return {
      message: normalizeWireMessage({ role: "assistant", content: responseJson.content }, "response"),
      responseTruncated: false,
      responsePreviewRecovered: false
    };
  }
  if (Array.isArray(responseJson.output)) {
    const texts = [];
    const thinkingParts = [];
    const toolCalls = [];
    let recognized = false;
    for (const item of responseJson.output) {
      const msg = normalizeWireMessage(item, "response");
      if (!msg) continue;
      recognized = true;
      if (msg.text) texts.push(msg.text);
      if (msg.thinking) thinkingParts.push(msg.thinking);
      if (msg.toolCalls) toolCalls.push(...msg.toolCalls);
    }
    if (recognized) {
      return {
        message: {
          role: "assistant",
          text: texts.join("\n").trim(),
          thinking: thinkingParts.join("\n\n").trim() || void 0,
          toolCalls: toolCalls.length > 0 ? toolCalls : void 0,
          source: "response"
        },
        responseTruncated: false,
        responsePreviewRecovered: false
      };
    }
  }
  return { message: null, responseTruncated: false, responsePreviewRecovered: false };
}
function extractTools(rawTools) {
  if (!Array.isArray(rawTools)) return [];
  const out = [];
  for (const item of rawTools) {
    if (!isRecord(item)) continue;
    if (isRecord(item.function)) {
      const fn = item.function;
      out.push({
        name: typeof fn.name === "string" && fn.name ? fn.name : "tool",
        description: typeof fn.description === "string" ? fn.description : void 0,
        parameters: fn.parameters
      });
      continue;
    }
    const name = typeof item.name === "string" && item.name ? item.name : typeof item.type === "string" ? item.type : "tool";
    const description = typeof item.description === "string" ? item.description : void 0;
    const parameters = item.input_schema ?? item.parameters;
    out.push({ name, description, parameters });
  }
  return out;
}
function normalizeConversation(requestJson, responseJson) {
  const { body, truncated, previewRecovered } = extractBody(requestJson);
  const observer = isRecord(requestJson) && isRecord(requestJson._hermes_observer) ? requestJson._hermes_observer : null;
  let observerSystem = null;
  if (observer) {
    if (typeof observer.system_prompt === "string") {
      observerSystem = observer.system_prompt;
    } else if (Array.isArray(observer.system_prompt)) {
      observerSystem = parseContentBlocks(observer.system_prompt).text || null;
    }
  }
  const observerMessages = observer && Array.isArray(observer.messages) ? observer.messages : null;
  const respInfo = extractResponseInfo(responseJson);
  if (!body && !observerSystem && !observerMessages) {
    return {
      recognized: Boolean(respInfo.message),
      truncated: truncated || respInfo.responseTruncated,
      previewRecovered: previewRecovered || respInfo.responsePreviewRecovered,
      systemTruncated: truncated,
      messagesTruncated: truncated,
      responseTruncated: respInfo.responseTruncated,
      responsePreviewRecovered: respInfo.responsePreviewRecovered,
      toolsTruncated: truncated,
      systemPrompt: null,
      messages: respInfo.message ? [respInfo.message] : [],
      tools: [],
      toolCount: 0
    };
  }
  let systemPrompt = observerSystem;
  if (!systemPrompt && body) {
    if (typeof body.system === "string") {
      systemPrompt = body.system;
    } else if (Array.isArray(body.system)) {
      systemPrompt = parseContentBlocks(body.system).text || null;
    } else if (typeof body.instructions === "string") {
      systemPrompt = body.instructions;
    }
  }
  const rawMessages = observerMessages ? observerMessages : body ? Array.isArray(body.messages) ? body.messages : Array.isArray(body.input) ? body.input : typeof body.input === "string" ? [{ role: "user", content: body.input }] : null : null;
  const normalized = [];
  let recognized = false;
  if (rawMessages) {
    recognized = true;
    for (const item of rawMessages) {
      const msg = normalizeWireMessage(item, "request");
      if (!msg) continue;
      if (msg.role === "system" && msg.text) {
        if (!systemPrompt) systemPrompt = msg.text;
        continue;
      }
      normalized.push(msg);
    }
  }
  if (respInfo.message) {
    recognized = true;
    normalized.push(respInfo.message);
  }
  const tools = body ? extractTools(body.tools) : [];
  return {
    recognized,
    truncated: truncated || respInfo.responseTruncated,
    previewRecovered: previewRecovered || respInfo.responsePreviewRecovered,
    systemTruncated: Boolean(truncated && !observerSystem),
    messagesTruncated: Boolean(truncated && !observerMessages),
    responseTruncated: respInfo.responseTruncated,
    responsePreviewRecovered: respInfo.responsePreviewRecovered,
    toolsTruncated: truncated,
    systemPrompt,
    messages: normalized,
    tools,
    toolCount: tools.length
  };
}

// components/JsonView.tsx
import { useMemo, useState } from "react";
import { Badge as Badge2 } from "@hermes/plugin-sdk";
import { jsx as jsx3, jsxs as jsxs2 } from "react/jsx-runtime";
function JsonNode({ name, value, depth = 0 }) {
  const isArray = Array.isArray(value);
  const isObject = typeof value === "object" && value !== null && !isArray;
  const entries = isArray ? value.map((v, i) => [String(i), v]) : isObject ? Object.entries(value) : null;
  const defaultOpen = depth < 2 && (entries ? entries.length <= 50 : true);
  const [open, setOpen] = useState(defaultOpen);
  if (!entries) {
    const formatted = typeof value === "string" ? JSON.stringify(value) : value === null ? "null" : String(value);
    const color = typeof value === "string" ? "#10b981" : typeof value === "number" ? "#0ea5e9" : typeof value === "boolean" ? "#f59e0b" : "var(--ui-text-tertiary)";
    return /* @__PURE__ */ jsxs2(
      "div",
      {
        style: {
          paddingLeft: 12,
          fontFamily: "var(--font-mono, ui-monospace, SFMono-Regular, Menlo, monospace)",
          fontSize: 11,
          lineHeight: "20px"
        },
        children: [
          name !== void 0 && /* @__PURE__ */ jsxs2("span", { style: { color: "var(--ui-text-secondary)" }, children: [
            '"',
            name,
            '": '
          ] }),
          /* @__PURE__ */ jsx3("span", { style: { overflowWrap: "anywhere", color }, children: formatted })
        ]
      }
    );
  }
  const openBracket = isArray ? "[" : "{";
  const closeBracket = isArray ? "]" : "}";
  return /* @__PURE__ */ jsxs2(
    "div",
    {
      style: {
        paddingLeft: 12,
        fontFamily: "var(--font-mono, ui-monospace, SFMono-Regular, Menlo, monospace)",
        fontSize: 11,
        lineHeight: "20px"
      },
      children: [
        /* @__PURE__ */ jsxs2(
          "button",
          {
            type: "button",
            onClick: () => setOpen((prev) => !prev),
            style: {
              display: "inline-flex",
              alignItems: "center",
              gap: 4,
              background: "none",
              border: "none",
              padding: 0,
              cursor: "pointer",
              textAlign: "left"
            },
            children: [
              /* @__PURE__ */ jsx3("span", { style: { color: "var(--ui-text-tertiary)" }, children: open ? "\u25BE" : "\u25B8" }),
              name !== void 0 && /* @__PURE__ */ jsxs2("span", { style: { color: "var(--ui-text-secondary)" }, children: [
                '"',
                name,
                '": '
              ] }),
              /* @__PURE__ */ jsx3("span", { style: { color: "var(--ui-text-tertiary)" }, children: open ? openBracket : `${openBracket} ${entries.length} ${isArray ? "items" : "keys"} ${closeBracket}` })
            ]
          }
        ),
        open && /* @__PURE__ */ jsxs2("div", { style: { borderLeft: "1px solid var(--ui-stroke-secondary)", paddingLeft: 8 }, children: [
          entries.map(([k, v]) => /* @__PURE__ */ jsx3(JsonNode, { name: isArray ? void 0 : k, value: v, depth: depth + 1 }, k)),
          /* @__PURE__ */ jsx3("div", { style: { paddingLeft: 12, color: "var(--ui-text-tertiary)" }, children: closeBracket })
        ] })
      ]
    }
  );
}
function JsonSection({ title, data }) {
  if (data == null) return null;
  const raw = JSON.stringify(data, null, 2);
  const keyCount = typeof data === "object" && data !== null ? Object.keys(data).length : 0;
  return /* @__PURE__ */ jsxs2(
    "div",
    {
      className: "lli-copy-scope",
      style: {
        borderRadius: 6,
        border: "1px solid var(--ui-stroke-secondary)",
        backgroundColor: "var(--ui-bg-secondary)",
        padding: 10
      },
      children: [
        /* @__PURE__ */ jsxs2(
          "div",
          {
            style: {
              display: "flex",
              alignItems: "center",
              justifyContent: "space-between",
              gap: 8,
              marginBottom: 8
            },
            children: [
              /* @__PURE__ */ jsxs2("div", { style: { display: "flex", alignItems: "center", gap: 6 }, children: [
                /* @__PURE__ */ jsx3("span", { style: { fontSize: 12, fontWeight: 600, color: "var(--ui-text-primary)" }, children: title }),
                /* @__PURE__ */ jsxs2(Badge2, { variant: "muted", size: "xs", children: [
                  keyCount,
                  " keys"
                ] })
              ] }),
              /* @__PURE__ */ jsx3(HoverCopyButton, { text: raw, label: "Copy JSON" })
            ]
          }
        ),
        /* @__PURE__ */ jsx3("div", { className: "lli-scroll", style: { overflowX: "auto" }, children: /* @__PURE__ */ jsx3(JsonNode, { value: data, depth: 0 }) })
      ]
    }
  );
}
function JsonView({ requestJson, responseJson, usageJson, errorJson }) {
  const recoveredPreview = useMemo(() => {
    if (typeof requestJson === "object" && requestJson !== null && !Array.isArray(requestJson)) {
      const rec = requestJson;
      if (rec._truncated === true && typeof rec.preview === "string") {
        return recoverTruncatedJson(rec.preview);
      }
      if (typeof rec.body === "object" && rec.body !== null && !Array.isArray(rec.body)) {
        const body = rec.body;
        if (body._truncated === true && typeof body.preview === "string") {
          return recoverTruncatedJson(body.preview);
        }
      }
    }
    return null;
  }, [requestJson]);
  return /* @__PURE__ */ jsxs2("div", { style: { display: "flex", flexDirection: "column", gap: 12 }, children: [
    /* @__PURE__ */ jsx3(JsonSection, { title: "Error", data: errorJson }),
    recoveredPreview != null && /* @__PURE__ */ jsx3(JsonSection, { title: "Request Preview (Parsed Partial JSON)", data: recoveredPreview }),
    /* @__PURE__ */ jsx3(JsonSection, { title: "Request", data: requestJson }),
    /* @__PURE__ */ jsx3(JsonSection, { title: "Response", data: responseJson }),
    /* @__PURE__ */ jsx3(JsonSection, { title: "Usage", data: usageJson })
  ] });
}

// components/MessageView.tsx
import { useState as useState2 } from "react";
import { Badge as Badge3, Button as Button2, EmptyState as EmptyState2 } from "@hermes/plugin-sdk";
import { Fragment, jsx as jsx4, jsxs as jsxs3 } from "react/jsx-runtime";
var COLLAPSE_THRESHOLD = 2e3;
var MONO_FONT = "var(--font-mono, ui-monospace, SFMono-Regular, Menlo, monospace)";
function CollapsibleText({
  text,
  mono,
  limit = COLLAPSE_THRESHOLD,
  style
}) {
  const [expanded, setExpanded] = useState2(false);
  const needsFold = text.length > limit;
  const shown = needsFold && !expanded ? `${text.slice(0, limit)}...` : text;
  return /* @__PURE__ */ jsxs3("div", { children: [
    /* @__PURE__ */ jsx4(
      "div",
      {
        style: {
          fontSize: mono ? 11.5 : 12.5,
          lineHeight: 1.55,
          overflowWrap: "anywhere",
          whiteSpace: "pre-wrap",
          fontFamily: mono ? MONO_FONT : void 0,
          color: "var(--ui-text-primary)",
          ...style
        },
        children: shown
      }
    ),
    needsFold && /* @__PURE__ */ jsx4(
      Button2,
      {
        variant: "ghost",
        size: "xs",
        style: { marginTop: 4, height: 22, padding: "0 6px", fontSize: 11 },
        onClick: () => setExpanded((prev) => !prev),
        children: expanded ? "Collapse" : `Show all (${text.length.toLocaleString()} chars)`
      }
    )
  ] });
}
function SectionDivider({ label, accentColor }) {
  const lineColor = accentColor ?? "var(--ui-stroke-secondary)";
  const textColor = accentColor ?? "var(--ui-text-tertiary)";
  return /* @__PURE__ */ jsxs3(
    "div",
    {
      className: "lli-nosel",
      style: {
        display: "flex",
        alignItems: "center",
        justifyContent: "center",
        gap: 10,
        margin: "6px 0 4px 0",
        fontSize: 10,
        fontWeight: 700,
        letterSpacing: "0.16em",
        textTransform: "uppercase",
        color: textColor
      },
      children: [
        /* @__PURE__ */ jsx4("span", { style: { flex: 1, maxWidth: 64, height: 1, backgroundColor: lineColor, opacity: 0.45 } }),
        /* @__PURE__ */ jsx4("span", { children: label }),
        /* @__PURE__ */ jsx4("span", { style: { flex: 1, maxWidth: 64, height: 1, backgroundColor: lineColor, opacity: 0.45 } })
      ]
    }
  );
}
function SystemBanner({ systemPrompt }) {
  const [expanded, setExpanded] = useState2(false);
  return /* @__PURE__ */ jsxs3(
    "div",
    {
      className: "lli-copy-scope",
      style: {
        borderRadius: 8,
        border: "1px solid rgba(239, 68, 68, 0.35)",
        backgroundColor: "rgba(239, 68, 68, 0.05)",
        overflow: "hidden"
      },
      children: [
        /* @__PURE__ */ jsxs3(
          "div",
          {
            style: {
              display: "flex",
              alignItems: "center",
              justifyContent: "space-between",
              gap: 8,
              padding: "7px 10px",
              backgroundColor: "rgba(239, 68, 68, 0.1)",
              borderBottom: expanded ? "1px solid rgba(239, 68, 68, 0.25)" : "none"
            },
            children: [
              /* @__PURE__ */ jsxs3(
                "button",
                {
                  type: "button",
                  onClick: () => setExpanded((prev) => !prev),
                  style: {
                    display: "flex",
                    alignItems: "center",
                    gap: 6,
                    flex: 1,
                    minWidth: 0,
                    background: "none",
                    border: "none",
                    padding: 0,
                    cursor: "pointer",
                    textAlign: "left",
                    fontFamily: MONO_FONT,
                    fontSize: 11,
                    fontWeight: 700,
                    letterSpacing: "0.06em",
                    textTransform: "uppercase",
                    color: "#ef4444"
                  },
                  children: [
                    /* @__PURE__ */ jsx4("span", { children: expanded ? "\u25BE" : "\u25B8" }),
                    /* @__PURE__ */ jsx4("span", { children: "System Configuration" }),
                    /* @__PURE__ */ jsxs3(
                      "span",
                      {
                        style: {
                          fontWeight: 500,
                          textTransform: "none",
                          letterSpacing: 0,
                          color: "var(--ui-text-tertiary)"
                        },
                        children: [
                          "(",
                          systemPrompt.length.toLocaleString(),
                          " chars)"
                        ]
                      }
                    )
                  ]
                }
              ),
              /* @__PURE__ */ jsx4(HoverCopyButton, { text: systemPrompt, label: "Copy system prompt" })
            ]
          }
        ),
        expanded && /* @__PURE__ */ jsx4(
          "div",
          {
            className: "lli-scroll",
            style: {
              padding: 10,
              maxHeight: 280,
              overflowY: "auto"
            },
            children: /* @__PURE__ */ jsx4(CollapsibleText, { text: systemPrompt, mono: true })
          }
        )
      ]
    }
  );
}
function ToolCallCard({ tc }) {
  const [expanded, setExpanded] = useState2(true);
  const formattedArgs = formatToolCallArgs(tc.args);
  const copyText = formatToolCallForCopy(tc);
  return /* @__PURE__ */ jsxs3(
    "div",
    {
      className: "lli-copy-scope",
      style: {
        borderRadius: 6,
        border: "1px solid rgba(245, 158, 11, 0.4)",
        backgroundColor: "rgba(245, 158, 11, 0.06)",
        overflow: "hidden"
      },
      children: [
        /* @__PURE__ */ jsxs3(
          "div",
          {
            style: {
              display: "flex",
              alignItems: "center",
              justifyContent: "space-between",
              gap: 8,
              padding: "6px 10px",
              backgroundColor: "rgba(245, 158, 11, 0.13)",
              borderBottom: expanded ? "1px solid rgba(245, 158, 11, 0.25)" : "none"
            },
            children: [
              /* @__PURE__ */ jsxs3(
                "button",
                {
                  type: "button",
                  onClick: () => setExpanded((prev) => !prev),
                  style: {
                    display: "flex",
                    alignItems: "center",
                    gap: 6,
                    flex: 1,
                    minWidth: 0,
                    background: "none",
                    border: "none",
                    padding: 0,
                    cursor: "pointer",
                    textAlign: "left",
                    fontFamily: MONO_FONT,
                    fontSize: 11.5,
                    fontWeight: 700,
                    color: "#d97706"
                  },
                  children: [
                    /* @__PURE__ */ jsx4("span", { children: expanded ? "\u25BE" : "\u25B8" }),
                    /* @__PURE__ */ jsxs3(
                      "span",
                      {
                        style: {
                          overflow: "hidden",
                          textOverflow: "ellipsis",
                          whiteSpace: "nowrap"
                        },
                        children: [
                          "Tool Call: ",
                          tc.name
                        ]
                      }
                    ),
                    tc.id && /* @__PURE__ */ jsx4(
                      "span",
                      {
                        style: {
                          fontWeight: 400,
                          fontSize: 10,
                          color: "var(--ui-text-tertiary)",
                          flexShrink: 0
                        },
                        children: tc.id
                      }
                    )
                  ]
                }
              ),
              /* @__PURE__ */ jsx4(HoverCopyButton, { text: copyText, label: "Copy tool call" })
            ]
          }
        ),
        expanded && /* @__PURE__ */ jsxs3("div", { style: { padding: "8px 10px" }, children: [
          /* @__PURE__ */ jsx4(
            "div",
            {
              className: "lli-nosel",
              style: {
                fontSize: 10,
                fontWeight: 600,
                letterSpacing: "0.08em",
                textTransform: "uppercase",
                color: "var(--ui-text-tertiary)",
                marginBottom: 4
              },
              children: "Arguments"
            }
          ),
          /* @__PURE__ */ jsx4(
            "pre",
            {
              className: "lli-scroll",
              style: {
                margin: 0,
                maxHeight: 360,
                overflowY: "auto",
                overflowX: "auto",
                whiteSpace: "pre-wrap",
                overflowWrap: "anywhere",
                fontFamily: MONO_FONT,
                fontSize: 11.5,
                lineHeight: 1.5,
                color: "var(--ui-text-primary)"
              },
              children: formattedArgs
            }
          )
        ] })
      ]
    }
  );
}
function ThinkingBlock({ thinking, defaultOpen }) {
  const [open, setOpen] = useState2(defaultOpen);
  return /* @__PURE__ */ jsxs3(
    "div",
    {
      className: "lli-copy-scope",
      style: {
        borderLeft: "2.5px solid #8b5cf6",
        borderRadius: "0 6px 6px 0",
        backgroundColor: "rgba(139, 92, 246, 0.08)",
        padding: "6px 10px"
      },
      children: [
        /* @__PURE__ */ jsxs3(
          "div",
          {
            style: {
              display: "flex",
              alignItems: "center",
              justifyContent: "space-between",
              gap: 8,
              marginBottom: open ? 4 : 0
            },
            children: [
              /* @__PURE__ */ jsx4(
                "button",
                {
                  type: "button",
                  onClick: () => setOpen((prev) => !prev),
                  style: {
                    background: "none",
                    border: "none",
                    padding: 0,
                    cursor: "pointer",
                    fontSize: 10.5,
                    fontWeight: 700,
                    letterSpacing: "0.06em",
                    textTransform: "uppercase",
                    color: "#8b5cf6"
                  },
                  children: open ? "\u25BE Thinking" : `\u25B8 Thinking (${thinking.length.toLocaleString()} chars)`
                }
              ),
              /* @__PURE__ */ jsx4(HoverCopyButton, { text: thinking, label: "Copy thinking" })
            ]
          }
        ),
        open && /* @__PURE__ */ jsx4(
          "div",
          {
            className: "lli-scroll",
            style: {
              maxHeight: 340,
              overflowY: "auto"
            },
            children: /* @__PURE__ */ jsx4(
              CollapsibleText,
              {
                text: thinking,
                style: { fontStyle: "italic", color: "var(--ui-text-secondary)" }
              }
            )
          }
        )
      ]
    }
  );
}
function ToolResultBlock({
  content,
  toolCallId,
  isError
}) {
  const accent = isError ? "#ef4444" : "#10b981";
  const bg = isError ? "rgba(239, 68, 68, 0.07)" : "rgba(16, 185, 129, 0.07)";
  const formattedContent = formatToolOutput(content);
  return /* @__PURE__ */ jsxs3(
    "div",
    {
      className: "lli-copy-scope",
      style: {
        borderLeft: `2.5px solid ${accent}`,
        borderRadius: "0 6px 6px 0",
        backgroundColor: bg,
        padding: "7px 10px"
      },
      children: [
        /* @__PURE__ */ jsxs3(
          "div",
          {
            style: {
              display: "flex",
              alignItems: "center",
              justifyContent: "space-between",
              gap: 8,
              marginBottom: 4
            },
            children: [
              /* @__PURE__ */ jsxs3("div", { style: { display: "flex", alignItems: "center", gap: 6, minWidth: 0, flexWrap: "wrap" }, children: [
                /* @__PURE__ */ jsx4(
                  "span",
                  {
                    style: {
                      fontSize: 10.5,
                      fontWeight: 700,
                      letterSpacing: "0.06em",
                      textTransform: "uppercase",
                      color: accent
                    },
                    children: isError ? "Tool Result (error)" : "Tool Result"
                  }
                ),
                toolCallId && /* @__PURE__ */ jsx4(
                  "span",
                  {
                    style: {
                      fontFamily: MONO_FONT,
                      fontSize: 10,
                      color: "var(--ui-text-tertiary)"
                    },
                    children: toolCallId
                  }
                )
              ] }),
              formattedContent && /* @__PURE__ */ jsx4(HoverCopyButton, { text: formattedContent, label: "Copy tool output" })
            ]
          }
        ),
        /* @__PURE__ */ jsx4(
          "div",
          {
            className: "lli-scroll",
            style: {
              maxHeight: 360,
              overflowY: "auto"
            },
            children: /* @__PURE__ */ jsx4(CollapsibleText, { text: formattedContent || "(empty output)", mono: true, limit: 1400 })
          }
        )
      ]
    }
  );
}
function RoleAvatar({ role }) {
  const isUser = role === "user";
  const isTool = role === "tool";
  const bg = isUser ? "#2563eb" : isTool ? "#10b981" : role === "developer" ? "#0ea5e9" : "#7c3aed";
  const label = isUser ? "U" : isTool ? "T" : role === "developer" ? "D" : "A";
  return /* @__PURE__ */ jsx4(
    "div",
    {
      className: "lli-nosel",
      style: {
        width: 26,
        height: 26,
        borderRadius: "9999px",
        backgroundColor: bg,
        color: "#ffffff",
        display: "flex",
        alignItems: "center",
        justifyContent: "center",
        fontSize: 11,
        fontWeight: 700,
        flexShrink: 0,
        marginTop: 4
      },
      children: label
    }
  );
}
function ChatMessageRow({ msg }) {
  const isUser = msg.role === "user";
  const isTool = msg.role === "tool";
  const isRightAligned = isUser || isTool;
  const copyPayload = formatMessageForCopy(msg);
  const bubbleStyle = isUser ? {
    borderRadius: "12px 3px 12px 12px",
    border: "1px solid rgba(37, 99, 235, 0.35)",
    backgroundColor: "rgba(37, 99, 235, 0.08)",
    padding: "10px 12px",
    minWidth: 0
  } : isTool ? {
    borderRadius: "12px 3px 12px 12px",
    border: "1px solid rgba(16, 185, 129, 0.38)",
    backgroundColor: "rgba(16, 185, 129, 0.07)",
    padding: "10px 12px",
    minWidth: 0
  } : {
    borderRadius: "3px 12px 12px 12px",
    border: msg.source === "response" ? "1px solid rgba(16, 185, 129, 0.45)" : "1px solid var(--ui-stroke-secondary)",
    backgroundColor: "var(--ui-bg-secondary)",
    padding: "10px 12px",
    minWidth: 0
  };
  return /* @__PURE__ */ jsx4(
    "div",
    {
      style: {
        display: "flex",
        width: "100%",
        justifyContent: isRightAligned ? "flex-end" : "flex-start"
      },
      children: /* @__PURE__ */ jsxs3(
        "div",
        {
          style: {
            display: "flex",
            flexDirection: isRightAligned ? "row-reverse" : "row",
            alignItems: "flex-start",
            gap: 8,
            maxWidth: isRightAligned ? "86%" : "90%"
          },
          children: [
            /* @__PURE__ */ jsx4(RoleAvatar, { role: msg.role }),
            /* @__PURE__ */ jsxs3("div", { className: "lli-copy-bubble", style: bubbleStyle, children: [
              /* @__PURE__ */ jsxs3(
                "div",
                {
                  className: "lli-copy-bubble-header",
                  style: {
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "space-between",
                    gap: 10,
                    marginBottom: 6
                  },
                  children: [
                    /* @__PURE__ */ jsxs3("div", { style: { display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap", minWidth: 0 }, children: [
                      /* @__PURE__ */ jsx4(
                        "span",
                        {
                          style: {
                            fontSize: 10.5,
                            fontWeight: 700,
                            letterSpacing: "0.07em",
                            textTransform: "uppercase",
                            color: isTool ? "#10b981" : "var(--ui-text-tertiary)"
                          },
                          children: msg.role
                        }
                      ),
                      isTool && msg.toolName && /* @__PURE__ */ jsx4(Badge3, { variant: "outline", size: "xs", children: msg.toolName }),
                      isTool && msg.toolCallId && /* @__PURE__ */ jsx4(
                        "span",
                        {
                          style: {
                            fontFamily: MONO_FONT,
                            fontSize: 10,
                            color: "var(--ui-text-tertiary)"
                          },
                          children: msg.toolCallId
                        }
                      ),
                      msg.source === "response" && /* @__PURE__ */ jsx4(Badge3, { variant: "success", size: "xs", children: "response" }),
                      msg.toolCalls && msg.toolCalls.length > 0 && /* @__PURE__ */ jsxs3(Badge3, { variant: "warn", size: "xs", children: [
                        msg.toolCalls.length,
                        " tool",
                        msg.toolCalls.length > 1 ? "s" : ""
                      ] })
                    ] }),
                    copyPayload && /* @__PURE__ */ jsx4(
                      HoverCopyButton,
                      {
                        text: copyPayload,
                        label: isTool ? "Copy tool output" : "Copy message"
                      }
                    )
                  ]
                }
              ),
              /* @__PURE__ */ jsxs3("div", { style: { display: "flex", flexDirection: "column", gap: 8 }, children: [
                msg.thinking && /* @__PURE__ */ jsx4(ThinkingBlock, { thinking: msg.thinking, defaultOpen: msg.source === "response" }),
                isTool ? /* @__PURE__ */ jsx4(
                  "div",
                  {
                    className: "lli-scroll",
                    style: {
                      maxHeight: 360,
                      overflowY: "auto"
                    },
                    children: /* @__PURE__ */ jsx4(
                      CollapsibleText,
                      {
                        text: msg.text ? formatToolOutput(msg.text) : "(empty output)",
                        mono: true,
                        limit: 1400
                      }
                    )
                  }
                ) : msg.text && /* @__PURE__ */ jsx4(CollapsibleText, { text: msg.text }),
                msg.toolCalls && msg.toolCalls.length > 0 && /* @__PURE__ */ jsx4("div", { style: { display: "flex", flexDirection: "column", gap: 8 }, children: msg.toolCalls.map((tc, idx) => /* @__PURE__ */ jsx4(ToolCallCard, { tc }, `${tc.id ?? tc.name}-${idx}`)) }),
                msg.toolResults && msg.toolResults.length > 0 && /* @__PURE__ */ jsx4("div", { style: { display: "flex", flexDirection: "column", gap: 8 }, children: msg.toolResults.map((tr, idx) => /* @__PURE__ */ jsx4(
                  ToolResultBlock,
                  {
                    content: tr.content,
                    toolCallId: tr.toolUseId,
                    isError: tr.isError
                  },
                  `${tr.toolUseId ?? "res"}-${idx}`
                )) })
              ] })
            ] })
          ]
        }
      )
    }
  );
}
function MessageView({
  conversation,
  requestJson,
  responseJson,
  errorJson,
  requestStatus
}) {
  const contextMessages = conversation.messages.filter((m) => m.source === "request");
  const responseMessages = conversation.messages.filter((m) => m.source === "response");
  const hasErrorPayload = requestStatus === "error" || errorJson != null;
  return /* @__PURE__ */ jsxs3("div", { style: { display: "flex", flexDirection: "column", gap: 12 }, children: [
    conversation.messagesTruncated && /* @__PURE__ */ jsx4(
      "div",
      {
        style: {
          borderRadius: 6,
          border: "1px solid rgba(245, 158, 11, 0.45)",
          backgroundColor: "rgba(245, 158, 11, 0.1)",
          padding: "8px 10px",
          fontSize: 12,
          color: "var(--ui-text-primary)"
        },
        children: conversation.previewRecovered ? "Recovered partial messages from Hermes truncated preview (strings capped at 1,000 chars, total at HERMES_PLUGIN_PAYLOAD_MAX_CHARS). Set HERMES_PLUGIN_PAYLOAD_MAX_CHARS=500000 in ~/.hermes/.env and restart Hermes for full payloads." : "Payload was truncated upstream by Hermes (HERMES_PLUGIN_PAYLOAD_MAX_CHARS). Check Raw JSON tab for the truncated preview or set HERMES_PLUGIN_PAYLOAD_MAX_CHARS=500000 in ~/.hermes/.env."
      }
    ),
    !conversation.recognized && !hasErrorPayload && /* @__PURE__ */ jsxs3(
      "div",
      {
        style: {
          borderRadius: 6,
          border: "1px solid var(--ui-stroke-secondary)",
          padding: 12,
          fontSize: 12,
          color: "var(--ui-text-secondary)"
        },
        children: [
          /* @__PURE__ */ jsx4("div", { style: { marginBottom: 8, fontWeight: 500 }, children: "Unrecognized message payload shape \u2014 inspect the Raw JSON tab for full payload." }),
          /* @__PURE__ */ jsx4(
            "pre",
            {
              className: "lli-scroll",
              style: {
                margin: 0,
                overflowX: "auto",
                fontFamily: MONO_FONT,
                fontSize: 11,
                color: "var(--ui-text-tertiary)"
              },
              children: JSON.stringify({ request: requestJson, response: responseJson }, null, 2)
            }
          )
        ]
      }
    ),
    conversation.systemPrompt && /* @__PURE__ */ jsx4(SystemBanner, { systemPrompt: conversation.systemPrompt }),
    contextMessages.length > 0 && /* @__PURE__ */ jsxs3(Fragment, { children: [
      /* @__PURE__ */ jsx4(SectionDivider, { label: `Context History (${contextMessages.length})` }),
      /* @__PURE__ */ jsx4("div", { style: { display: "flex", flexDirection: "column", gap: 10 }, children: contextMessages.map((msg, idx) => /* @__PURE__ */ jsx4(ChatMessageRow, { msg }, `ctx-${idx}`)) })
    ] }),
    (responseMessages.length > 0 || hasErrorPayload || conversation.responseTruncated) && /* @__PURE__ */ jsxs3(Fragment, { children: [
      /* @__PURE__ */ jsx4(
        SectionDivider,
        {
          label: hasErrorPayload && responseMessages.length === 0 ? "Request Error" : "Model Response",
          accentColor: hasErrorPayload && responseMessages.length === 0 ? "#ef4444" : "#10b981"
        }
      ),
      conversation.responseTruncated && /* @__PURE__ */ jsx4(
        "div",
        {
          style: {
            borderRadius: 6,
            border: "1px solid rgba(245, 158, 11, 0.45)",
            backgroundColor: "rgba(245, 158, 11, 0.1)",
            padding: "8px 10px",
            fontSize: 12,
            color: "var(--ui-text-primary)"
          },
          children: conversation.responsePreviewRecovered ? "Recovered partial response from Hermes truncated preview (incomplete answer; strings capped at HERMES_PLUGIN_PAYLOAD_MAX_CHARS). Check Raw JSON or set HERMES_PLUGIN_PAYLOAD_MAX_CHARS=500000 for complete responses." : "Response payload was truncated upstream by Hermes (HERMES_PLUGIN_PAYLOAD_MAX_CHARS). Check Raw JSON tab for details."
        }
      ),
      responseMessages.map((msg, idx) => /* @__PURE__ */ jsx4(ChatMessageRow, { msg }, `resp-${idx}`)),
      responseMessages.length === 0 && hasErrorPayload && /* @__PURE__ */ jsxs3(
        "div",
        {
          className: "lli-copy-scope",
          style: {
            borderRadius: 8,
            border: "1px solid rgba(239, 68, 68, 0.45)",
            backgroundColor: "rgba(239, 68, 68, 0.08)",
            padding: 10
          },
          children: [
            /* @__PURE__ */ jsxs3(
              "div",
              {
                style: {
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "space-between",
                  marginBottom: 6
                },
                children: [
                  /* @__PURE__ */ jsx4(Badge3, { variant: "destructive", size: "xs", children: "error" }),
                  errorJson != null && /* @__PURE__ */ jsx4(
                    HoverCopyButton,
                    {
                      text: JSON.stringify(errorJson, null, 2),
                      label: "Copy error JSON"
                    }
                  )
                ]
              }
            ),
            /* @__PURE__ */ jsx4(
              "pre",
              {
                className: "lli-scroll",
                style: {
                  margin: 0,
                  overflowX: "auto",
                  whiteSpace: "pre-wrap",
                  overflowWrap: "anywhere",
                  fontFamily: MONO_FONT,
                  fontSize: 11.5,
                  color: "var(--ui-text-primary)"
                },
                children: errorJson != null ? JSON.stringify(errorJson, null, 2) : "API request failed without an error payload."
              }
            )
          ]
        }
      )
    ] }),
    conversation.recognized && conversation.messages.length === 0 && !hasErrorPayload && /* @__PURE__ */ jsx4("div", { style: { padding: 16 }, children: /* @__PURE__ */ jsx4(
      EmptyState2,
      {
        title: "No messages captured",
        description: "Check the System, Tools, or Raw JSON tabs for request details."
      }
    ) })
  ] });
}

// components/SystemView.tsx
import { Badge as Badge4, EmptyState as EmptyState3 } from "@hermes/plugin-sdk";
import { jsx as jsx5, jsxs as jsxs4 } from "react/jsx-runtime";
function SystemView({ systemPrompt, truncated, previewRecovered }) {
  if (!systemPrompt) {
    return /* @__PURE__ */ jsx5("div", { style: { padding: 24 }, children: /* @__PURE__ */ jsx5(
      EmptyState3,
      {
        title: "No system prompt",
        description: truncated ? "Request payload was truncated upstream by Hermes (HERMES_PLUGIN_PAYLOAD_MAX_CHARS) before any system prompt appeared in preview. Set HERMES_PLUGIN_PAYLOAD_MAX_CHARS=500000 in ~/.hermes/.env and restart Hermes." : "This request did not include a top-level system or instructions field."
      }
    ) });
  }
  const lineCount = systemPrompt.split("\n").length;
  return /* @__PURE__ */ jsxs4("div", { style: { display: "flex", flexDirection: "column", gap: 10 }, children: [
    truncated && /* @__PURE__ */ jsx5(
      "div",
      {
        style: {
          borderRadius: 6,
          border: "1px solid rgba(245, 158, 11, 0.45)",
          backgroundColor: "rgba(245, 158, 11, 0.1)",
          padding: "8px 10px",
          fontSize: 12,
          color: "var(--ui-text-primary)"
        },
        children: previewRecovered ? "Recovered partial system prompt from Hermes truncated preview (Hermes caps strings at 1,000 chars and JSON at HERMES_PLUGIN_PAYLOAD_MAX_CHARS, default 50,000). Set HERMES_PLUGIN_PAYLOAD_MAX_CHARS=500000 in ~/.hermes/.env and restart Hermes to capture full prompts." : "Payload was truncated upstream by Hermes (HERMES_PLUGIN_PAYLOAD_MAX_CHARS). The text below may be incomplete."
      }
    ),
    /* @__PURE__ */ jsxs4(
      "div",
      {
        className: "lli-copy-scope",
        style: {
          ...CARD_BOX_STYLE,
          backgroundColor: "var(--ui-bg-secondary)"
        },
        children: [
          /* @__PURE__ */ jsxs4(
            "div",
            {
              style: {
                display: "flex",
                alignItems: "center",
                justifyContent: "space-between",
                gap: 8,
                marginBottom: 10,
                paddingBottom: 8,
                borderBottom: "1px solid var(--ui-stroke-secondary)"
              },
              children: [
                /* @__PURE__ */ jsxs4("div", { style: { display: "flex", alignItems: "center", gap: 6 }, children: [
                  /* @__PURE__ */ jsx5(Badge4, { variant: "muted", size: "xs", children: "system" }),
                  /* @__PURE__ */ jsxs4(
                    "span",
                    {
                      style: {
                        fontSize: 11,
                        fontVariantNumeric: "tabular-nums",
                        color: "var(--ui-text-tertiary)"
                      },
                      children: [
                        systemPrompt.length.toLocaleString(),
                        " chars \xB7 ",
                        lineCount.toLocaleString(),
                        " lines"
                      ]
                    }
                  )
                ] }),
                /* @__PURE__ */ jsx5(HoverCopyButton, { text: systemPrompt, label: "Copy system prompt" })
              ]
            }
          ),
          /* @__PURE__ */ jsx5(
            "pre",
            {
              style: {
                margin: 0,
                whiteSpace: "pre-wrap",
                overflowWrap: "anywhere",
                fontFamily: "var(--font-mono, ui-monospace, SFMono-Regular, Menlo, monospace)",
                fontSize: 12,
                lineHeight: 1.55,
                color: "var(--ui-text-primary)"
              },
              children: systemPrompt
            }
          )
        ]
      }
    )
  ] });
}

// components/ToolsView.tsx
import { useMemo as useMemo2, useState as useState3 } from "react";
import { Badge as Badge5, Button as Button3, EmptyState as EmptyState4, SearchField } from "@hermes/plugin-sdk";
import { jsx as jsx6, jsxs as jsxs5 } from "react/jsx-runtime";
function ToolsView({ tools, toolCount, truncated, previewRecovered }) {
  const [filter, setFilter] = useState3("");
  const [expandedMap, setExpandedMap] = useState3({});
  const filtered = useMemo2(() => {
    const q = filter.trim().toLowerCase();
    if (!q) return tools;
    return tools.filter(
      (tool) => tool.name.toLowerCase().includes(q) || tool.description && tool.description.toLowerCase().includes(q)
    );
  }, [tools, filter]);
  if (tools.length === 0) {
    return /* @__PURE__ */ jsx6("div", { style: { padding: 24 }, children: /* @__PURE__ */ jsx6(
      EmptyState4,
      {
        title: "No tools captured in payload",
        description: truncated ? previewRecovered ? `Payload was truncated by Hermes at HERMES_PLUGIN_PAYLOAD_MAX_CHARS (${toolCount} tool(s) reported in metadata) before the tools array in preview. Set HERMES_PLUGIN_PAYLOAD_MAX_CHARS=500000 in ~/.hermes/.env and restart Hermes.` : `Payload was truncated upstream (${toolCount} tool count recorded in metadata). Set HERMES_PLUGIN_PAYLOAD_MAX_CHARS=500000 in ~/.hermes/.env and restart Hermes.` : "This LLM request did not declare any function or tool definitions."
      }
    ) });
  }
  const allExpanded = filtered.length > 0 && filtered.every((t) => expandedMap[t.name]);
  const toggleAll = () => {
    const nextState = !allExpanded;
    const updated = {};
    for (const t of filtered) {
      updated[t.name] = nextState;
    }
    setExpandedMap((prev) => ({ ...prev, ...updated }));
  };
  return /* @__PURE__ */ jsxs5("div", { style: { display: "flex", flexDirection: "column", gap: 10 }, children: [
    /* @__PURE__ */ jsxs5("div", { style: { display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }, children: [
      /* @__PURE__ */ jsx6("div", { style: { flex: 1, minWidth: 160 }, children: /* @__PURE__ */ jsx6(
        SearchField,
        {
          placeholder: `Filter ${tools.length} tools...`,
          value: filter,
          onChange: setFilter,
          onClear: () => setFilter(""),
          variant: "box"
        }
      ) }),
      /* @__PURE__ */ jsx6(Button3, { variant: "outline", size: "xs", onClick: toggleAll, children: allExpanded ? "Collapse All" : "Expand All" })
    ] }),
    filtered.length === 0 && /* @__PURE__ */ jsxs5(
      "div",
      {
        style: {
          padding: "20px 12px",
          textAlign: "center",
          fontSize: 12,
          color: "var(--ui-text-tertiary)"
        },
        children: [
          'No tool definitions match "',
          filter,
          '".'
        ]
      }
    ),
    filtered.map((tool, idx) => {
      const isOpen = Boolean(expandedMap[tool.name]);
      const schemaStr = tool.parameters !== void 0 ? JSON.stringify(tool.parameters, null, 2) : null;
      return /* @__PURE__ */ jsxs5(
        "div",
        {
          className: "lli-copy-scope",
          style: {
            ...CARD_BOX_STYLE,
            backgroundColor: "var(--ui-bg-secondary)"
          },
          children: [
            /* @__PURE__ */ jsxs5(
              "div",
              {
                style: {
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "space-between",
                  gap: 8
                },
                children: [
                  /* @__PURE__ */ jsxs5(
                    "button",
                    {
                      type: "button",
                      onClick: () => setExpandedMap((prev) => ({ ...prev, [tool.name]: !prev[tool.name] })),
                      style: {
                        display: "flex",
                        alignItems: "center",
                        gap: 6,
                        flex: 1,
                        minWidth: 0,
                        background: "none",
                        border: "none",
                        padding: 0,
                        cursor: "pointer",
                        textAlign: "left",
                        color: "var(--ui-text-primary)"
                      },
                      children: [
                        /* @__PURE__ */ jsx6("span", { style: { color: "var(--ui-text-tertiary)", fontSize: 12 }, children: isOpen ? "\u25BE" : "\u25B8" }),
                        /* @__PURE__ */ jsx6(
                          "span",
                          {
                            style: {
                              fontFamily: "var(--font-mono, ui-monospace, SFMono-Regular, Menlo, monospace)",
                              fontSize: 12,
                              fontWeight: 600,
                              overflow: "hidden",
                              textOverflow: "ellipsis",
                              whiteSpace: "nowrap"
                            },
                            children: tool.name
                          }
                        ),
                        /* @__PURE__ */ jsxs5(Badge5, { variant: "muted", size: "xs", children: [
                          "#",
                          idx + 1
                        ] })
                      ]
                    }
                  ),
                  schemaStr && /* @__PURE__ */ jsx6(HoverCopyButton, { text: schemaStr, label: "Copy schema" })
                ]
              }
            ),
            tool.description && /* @__PURE__ */ jsx6(
              "div",
              {
                style: {
                  marginTop: 6,
                  fontSize: 12,
                  lineHeight: 1.45,
                  color: "var(--ui-text-secondary)",
                  whiteSpace: "pre-wrap",
                  overflowWrap: "anywhere"
                },
                children: tool.description
              }
            ),
            isOpen && schemaStr && /* @__PURE__ */ jsx6(
              "pre",
              {
                className: "lli-scroll",
                style: {
                  margin: "8px 0 0 0",
                  padding: 8,
                  borderRadius: 4,
                  border: "1px solid var(--ui-stroke-secondary)",
                  backgroundColor: "var(--ui-bg-quaternary, rgba(128,128,128,0.08))",
                  overflowX: "auto",
                  fontFamily: "var(--font-mono, ui-monospace, SFMono-Regular, Menlo, monospace)",
                  fontSize: 11,
                  lineHeight: 1.45,
                  color: "var(--ui-text-secondary)"
                },
                children: schemaStr
              }
            )
          ]
        },
        `${tool.name}-${idx}`
      );
    })
  ] });
}

// components/UsageView.tsx
import { jsx as jsx7, jsxs as jsxs6 } from "react/jsx-runtime";
function UsageView({ detail }) {
  const inp = detail.input_tokens ?? 0;
  const out = detail.output_tokens ?? 0;
  const total = Math.max(1, inp + out);
  const inPct = Math.round(inp / total * 100);
  const outPct = 100 - inPct;
  const ttftMs = detail.first_chunk_at != null && detail.started_at != null ? Math.max(0, (detail.first_chunk_at - detail.started_at) * 1e3) : null;
  const tokensPerMessage = detail.message_count && detail.message_count > 0 && detail.input_tokens != null ? Math.round(detail.input_tokens / detail.message_count) : null;
  const tokensPerTool = detail.assistant_tool_call_count && detail.assistant_tool_call_count > 0 && detail.output_tokens != null ? Math.round(detail.output_tokens / detail.assistant_tool_call_count) : null;
  const usageEntries = detail.usage_json && typeof detail.usage_json === "object" ? Object.entries(detail.usage_json) : [];
  return /* @__PURE__ */ jsxs6("div", { style: { display: "flex", flexDirection: "column", gap: 12, fontSize: 12 }, children: [
    /* @__PURE__ */ jsx7(
      "div",
      {
        style: {
          display: "grid",
          gridTemplateColumns: "repeat(4, minmax(0, 1fr))",
          gap: 8
        },
        children: [
          ["Input Tokens", formatTokens(detail.input_tokens)],
          ["Output Tokens", formatTokens(detail.output_tokens)],
          ["Duration", formatDuration(detail.duration_ms)],
          ["TTFT", formatDuration(ttftMs)]
        ].map(([label, val]) => /* @__PURE__ */ jsxs6("div", { style: CARD_BOX_STYLE, children: [
          /* @__PURE__ */ jsx7("div", { style: { fontSize: 11, color: "var(--ui-text-tertiary)" }, children: label }),
          /* @__PURE__ */ jsx7(
            "div",
            {
              style: {
                marginTop: 2,
                fontSize: 14,
                fontWeight: 600,
                fontVariantNumeric: "tabular-nums"
              },
              children: val
            }
          )
        ] }, label))
      }
    ),
    /* @__PURE__ */ jsxs6("div", { style: CARD_BOX_STYLE, children: [
      /* @__PURE__ */ jsxs6(
        "div",
        {
          style: {
            display: "flex",
            justifyContent: "space-between",
            marginBottom: 6,
            fontSize: 11,
            color: "var(--ui-text-secondary)"
          },
          children: [
            /* @__PURE__ */ jsxs6("span", { children: [
              "Input (",
              inPct,
              "%)"
            ] }),
            /* @__PURE__ */ jsxs6("span", { children: [
              "Output (",
              outPct,
              "%)"
            ] })
          ]
        }
      ),
      /* @__PURE__ */ jsxs6(
        "div",
        {
          style: {
            display: "flex",
            height: 10,
            width: "100%",
            overflow: "hidden",
            borderRadius: 9999,
            backgroundColor: "var(--ui-bg-quaternary, rgba(128,128,128,0.15))"
          },
          children: [
            /* @__PURE__ */ jsx7("div", { style: { height: "100%", width: `${inPct}%`, backgroundColor: "var(--ui-accent)" } }),
            /* @__PURE__ */ jsx7("div", { style: { height: "100%", width: `${outPct}%`, backgroundColor: "#10b981" } })
          ]
        }
      )
    ] }),
    /* @__PURE__ */ jsx7(
      "div",
      {
        style: {
          ...CARD_BOX_STYLE,
          display: "grid",
          gridTemplateColumns: "repeat(2, minmax(0, 1fr))",
          gap: 8,
          fontSize: 11
        },
        children: [
          ["Finish Reason", detail.finish_reason ?? "\u2014"],
          ["Retries", String(detail.retry_count ?? 0)],
          ["Messages / Tools", `${detail.message_count ?? "\u2014"} / ${detail.tool_count ?? "\u2014"}`],
          ["Approx Pre Tokens", formatTokens(detail.approx_input_tokens)],
          ["Input / Msg", formatTokens(tokensPerMessage)],
          ["Output / Tool Call", formatTokens(tokensPerTool)]
        ].map(([label, val]) => /* @__PURE__ */ jsxs6("div", { children: [
          /* @__PURE__ */ jsxs6("span", { style: { color: "var(--ui-text-tertiary)" }, children: [
            label,
            ": "
          ] }),
          /* @__PURE__ */ jsx7(
            "span",
            {
              style: {
                fontFamily: "var(--font-mono, ui-monospace, SFMono-Regular, Menlo, monospace)"
              },
              children: val
            }
          )
        ] }, label))
      }
    ),
    usageEntries.length > 0 && /* @__PURE__ */ jsxs6("div", { style: CARD_BOX_STYLE, children: [
      /* @__PURE__ */ jsx7("div", { style: { marginBottom: 8, fontSize: 12, fontWeight: 600 }, children: "Raw Usage Fields" }),
      /* @__PURE__ */ jsx7(
        "div",
        {
          style: {
            display: "grid",
            gridTemplateColumns: "repeat(2, minmax(0, 1fr))",
            columnGap: 16,
            rowGap: 4,
            fontFamily: "var(--font-mono, ui-monospace, SFMono-Regular, Menlo, monospace)",
            fontSize: 11
          },
          children: usageEntries.map(([k, v]) => /* @__PURE__ */ jsxs6(
            "div",
            {
              style: {
                display: "flex",
                alignItems: "center",
                justifyContent: "space-between",
                gap: 8,
                borderBottom: "1px solid var(--ui-stroke-secondary)",
                padding: "2px 0"
              },
              children: [
                /* @__PURE__ */ jsx7(
                  "span",
                  {
                    style: {
                      overflow: "hidden",
                      textOverflow: "ellipsis",
                      whiteSpace: "nowrap",
                      color: "var(--ui-text-tertiary)"
                    },
                    children: k
                  }
                ),
                /* @__PURE__ */ jsx7("span", { style: { color: "var(--ui-text-primary)" }, children: typeof v === "object" && v !== null ? JSON.stringify(v) : String(v) })
              ]
            },
            k
          ))
        }
      )
    ] })
  ] });
}

// components/RequestDetail.tsx
import { jsx as jsx8, jsxs as jsxs7 } from "react/jsx-runtime";
var BASE_SCROLL_PADDING = 12;
var CHAT_FAB_CLEARANCE = 100;
var VALID_TABS = /* @__PURE__ */ new Set(["chat", "system", "tools", "usage", "raw"]);
function parseDetailTab(value) {
  return typeof value === "string" && VALID_TABS.has(value) ? value : "chat";
}
function RequestDetail({ requestId, requestSeq, tab, onTabChange }) {
  const { data, isLoading, error } = useRequestDetail(requestId);
  const conversation = useMemo3(
    () => data ? normalizeConversation(data.request_json, data.response_json) : null,
    [data]
  );
  const scrollRef = useRef(null);
  const [scrollState, setScrollState] = useState4({ scrollable: false, atTop: true, atBottom: true });
  const updateScrollState = useCallback(() => {
    const el = scrollRef.current;
    if (!el) return;
    const currentPaddingBottom = parseFloat(el.style.paddingBottom) || BASE_SCROLL_PADDING;
    const extraBottomPadding = Math.max(0, currentPaddingBottom - BASE_SCROLL_PADDING);
    const scrollable = el.scrollHeight - extraBottomPadding - el.clientHeight > 12;
    const atTop = el.scrollTop <= 8;
    const atBottom = el.scrollTop + el.clientHeight >= el.scrollHeight - 8;
    setScrollState(
      (prev) => prev.scrollable === scrollable && prev.atTop === atTop && prev.atBottom === atBottom ? prev : { scrollable, atTop, atBottom }
    );
  }, []);
  useEffect(() => {
    const el = scrollRef.current;
    if (el) {
      el.scrollTop = 0;
    }
    const raf = requestAnimationFrame(updateScrollState);
    return () => cancelAnimationFrame(raf);
  }, [requestId, tab, updateScrollState]);
  useEffect(() => {
    const el = scrollRef.current;
    if (!el) return;
    const raf = requestAnimationFrame(updateScrollState);
    if (typeof ResizeObserver === "undefined") {
      return () => cancelAnimationFrame(raf);
    }
    const observer = new ResizeObserver(updateScrollState);
    observer.observe(el);
    if (el.firstElementChild) {
      observer.observe(el.firstElementChild);
    }
    return () => {
      cancelAnimationFrame(raf);
      observer.disconnect();
    };
  }, [data, tab, conversation?.messages.length, scrollState.scrollable, updateScrollState]);
  const scrollToEdge = (edge) => {
    const el = scrollRef.current;
    if (!el) return;
    const reducedMotion = typeof window !== "undefined" && window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
    el.scrollTo({
      top: edge === "top" ? 0 : el.scrollHeight,
      behavior: reducedMotion ? "auto" : "smooth"
    });
  };
  if (requestId == null) {
    return /* @__PURE__ */ jsx8(
      "div",
      {
        style: {
          ...PANE_COLUMN_STYLE,
          flex: 1,
          alignItems: "center",
          justifyContent: "center",
          padding: 24
        },
        children: /* @__PURE__ */ jsx8(
          EmptyState5,
          {
            title: "Select a request",
            description: "Pick any request in the middle pane to inspect chat messages, system prompt, tools, usage, and raw JSON."
          }
        )
      }
    );
  }
  if (isLoading) {
    return /* @__PURE__ */ jsxs7("div", { style: { ...PANE_COLUMN_STYLE, flex: 1, gap: 12, padding: 16 }, children: [
      /* @__PURE__ */ jsx8(Skeleton2, { className: "h-8 w-full" }),
      /* @__PURE__ */ jsx8(Skeleton2, { className: "h-24 w-full" }),
      /* @__PURE__ */ jsx8(Skeleton2, { className: "h-48 w-full" })
    ] });
  }
  if (error || !data || !conversation) {
    return /* @__PURE__ */ jsx8(
      "div",
      {
        style: {
          ...PANE_COLUMN_STYLE,
          flex: 1,
          alignItems: "center",
          justifyContent: "center",
          padding: 24
        },
        children: /* @__PURE__ */ jsx8(
          EmptyState5,
          {
            title: "Request unavailable",
            description: "The selected request could not be loaded (it may have been pruned)."
          }
        )
      }
    );
  }
  const handleTab = (next) => {
    const valid = parseDetailTab(next);
    onTabChange(valid);
    try {
      getContext().storage.set("lastDetailTab", valid);
    } catch {
    }
  };
  const isError = data.status === "error";
  const toolDisplayCount = conversation.tools.length || data.tool_count || conversation.toolCount;
  return /* @__PURE__ */ jsxs7("div", { style: { ...PANE_COLUMN_STYLE, flex: 1 }, children: [
    /* @__PURE__ */ jsxs7("div", { style: { ...PANE_HEADER_STYLE, flexWrap: "wrap" }, children: [
      /* @__PURE__ */ jsxs7("div", { style: { display: "flex", alignItems: "center", gap: 6, minWidth: 0, fontSize: 12 }, children: [
        /* @__PURE__ */ jsx8(StatusDot2, { tone: isError ? "bad" : "good" }),
        /* @__PURE__ */ jsxs7(
          "span",
          {
            style: {
              fontFamily: "var(--font-mono, ui-monospace, SFMono-Regular, Menlo, monospace)",
              color: "var(--ui-text-tertiary)"
            },
            children: [
              "#",
              data.session_seq ?? requestSeq ?? data.id
            ]
          }
        ),
        /* @__PURE__ */ jsx8(
          "span",
          {
            style: {
              overflow: "hidden",
              textOverflow: "ellipsis",
              whiteSpace: "nowrap",
              fontWeight: 600,
              color: "var(--ui-text-primary)"
            },
            children: data.response_model ?? data.model ?? "unknown"
          }
        ),
        data.provider && /* @__PURE__ */ jsx8(Badge6, { variant: "outline", size: "xs", children: data.provider }),
        data.api_mode && /* @__PURE__ */ jsx8(Badge6, { variant: "muted", size: "xs", children: data.api_mode })
      ] }),
      /* @__PURE__ */ jsxs7(
        "div",
        {
          style: {
            display: "flex",
            alignItems: "center",
            gap: 10,
            fontSize: 11,
            fontVariantNumeric: "tabular-nums",
            color: "var(--ui-text-tertiary)"
          },
          children: [
            /* @__PURE__ */ jsxs7("span", { children: [
              "\u2B06",
              formatTokens(data.input_tokens),
              " \u2B07",
              formatTokens(data.output_tokens)
            ] }),
            /* @__PURE__ */ jsx8("span", { children: formatDuration(data.duration_ms) })
          ]
        }
      )
    ] }),
    /* @__PURE__ */ jsxs7(
      Tabs,
      {
        value: tab,
        onValueChange: handleTab,
        style: {
          display: "flex",
          flexDirection: "column",
          flex: 1,
          minHeight: 0,
          gap: 0,
          overflow: "hidden"
        },
        children: [
          /* @__PURE__ */ jsx8(
            "div",
            {
              style: {
                padding: "6px 12px",
                borderBottom: "1px solid var(--ui-stroke-secondary)",
                flexShrink: 0
              },
              children: /* @__PURE__ */ jsxs7(TabsList, { style: { height: 28 }, children: [
                /* @__PURE__ */ jsxs7(TabsTrigger, { value: "chat", style: { height: 22, padding: "0 10px", fontSize: 12 }, children: [
                  "Chat (",
                  conversation.messages.length,
                  ")"
                ] }),
                /* @__PURE__ */ jsx8(TabsTrigger, { value: "system", style: { height: 22, padding: "0 10px", fontSize: 12 }, children: "System" }),
                /* @__PURE__ */ jsxs7(TabsTrigger, { value: "tools", style: { height: 22, padding: "0 10px", fontSize: 12 }, children: [
                  "Tools (",
                  toolDisplayCount,
                  ")"
                ] }),
                /* @__PURE__ */ jsx8(TabsTrigger, { value: "usage", style: { height: 22, padding: "0 10px", fontSize: 12 }, children: "Usage" }),
                /* @__PURE__ */ jsx8(TabsTrigger, { value: "raw", style: { height: 22, padding: "0 10px", fontSize: 12 }, children: "Raw JSON" })
              ] })
            }
          ),
          /* @__PURE__ */ jsxs7(
            "div",
            {
              style: {
                position: "relative",
                flex: 1,
                minHeight: 0,
                display: "flex",
                flexDirection: "column",
                overflow: "hidden"
              },
              children: [
                /* @__PURE__ */ jsxs7(
                  "div",
                  {
                    ref: scrollRef,
                    onScroll: updateScrollState,
                    className: "lli-scroll",
                    style: {
                      ...PANE_SCROLL_BODY_STYLE,
                      paddingTop: BASE_SCROLL_PADDING,
                      paddingRight: BASE_SCROLL_PADDING,
                      paddingLeft: BASE_SCROLL_PADDING,
                      paddingBottom: tab === "chat" && scrollState.scrollable ? CHAT_FAB_CLEARANCE : BASE_SCROLL_PADDING
                    },
                    children: [
                      tab === "chat" && /* @__PURE__ */ jsx8(
                        MessageView,
                        {
                          conversation,
                          requestJson: data.request_json,
                          responseJson: data.response_json,
                          errorJson: data.error_json,
                          requestStatus: data.status
                        }
                      ),
                      tab === "system" && /* @__PURE__ */ jsx8(
                        SystemView,
                        {
                          systemPrompt: conversation.systemPrompt,
                          truncated: conversation.systemTruncated,
                          previewRecovered: conversation.previewRecovered
                        }
                      ),
                      tab === "tools" && /* @__PURE__ */ jsx8(
                        ToolsView,
                        {
                          tools: conversation.tools,
                          toolCount: toolDisplayCount,
                          truncated: conversation.toolsTruncated,
                          previewRecovered: conversation.previewRecovered
                        }
                      ),
                      tab === "usage" && /* @__PURE__ */ jsx8(UsageView, { detail: data }),
                      tab === "raw" && /* @__PURE__ */ jsx8(
                        JsonView,
                        {
                          requestJson: data.request_json,
                          responseJson: data.response_json,
                          usageJson: data.usage_json,
                          errorJson: data.error_json
                        }
                      )
                    ]
                  }
                ),
                tab === "chat" && scrollState.scrollable && /* @__PURE__ */ jsxs7(
                  "div",
                  {
                    style: {
                      position: "absolute",
                      right: 16,
                      bottom: 16,
                      display: "flex",
                      flexDirection: "column",
                      gap: 8,
                      zIndex: 20
                    },
                    children: [
                      /* @__PURE__ */ jsx8(
                        "button",
                        {
                          type: "button",
                          className: "lli-scroll-fab",
                          "aria-label": "Scroll to top",
                          title: "Scroll to top",
                          disabled: scrollState.atTop,
                          onClick: () => scrollToEdge("top"),
                          children: /* @__PURE__ */ jsxs7(
                            "svg",
                            {
                              width: "15",
                              height: "15",
                              viewBox: "0 0 24 24",
                              fill: "none",
                              stroke: "currentColor",
                              strokeWidth: "2.2",
                              strokeLinecap: "round",
                              strokeLinejoin: "round",
                              "aria-hidden": "true",
                              children: [
                                /* @__PURE__ */ jsx8("path", { d: "M12 19V5" }),
                                /* @__PURE__ */ jsx8("path", { d: "m5 12 7-7 7 7" })
                              ]
                            }
                          )
                        }
                      ),
                      /* @__PURE__ */ jsx8(
                        "button",
                        {
                          type: "button",
                          className: "lli-scroll-fab lli-scroll-fab-down",
                          "aria-label": "Scroll to bottom",
                          title: "Scroll to bottom",
                          disabled: scrollState.atBottom,
                          onClick: () => scrollToEdge("bottom"),
                          children: /* @__PURE__ */ jsxs7(
                            "svg",
                            {
                              width: "15",
                              height: "15",
                              viewBox: "0 0 24 24",
                              fill: "none",
                              stroke: "currentColor",
                              strokeWidth: "2.2",
                              strokeLinecap: "round",
                              strokeLinejoin: "round",
                              "aria-hidden": "true",
                              children: [
                                /* @__PURE__ */ jsx8("path", { d: "M12 5v14" }),
                                /* @__PURE__ */ jsx8("path", { d: "m19 12-7 7-7-7" })
                              ]
                            }
                          )
                        }
                      )
                    ]
                  }
                )
              ]
            }
          )
        ]
      }
    )
  ] });
}

// components/RequestList.tsx
import { useCallback as useCallback2, useEffect as useEffect2, useRef as useRef2, useState as useState5 } from "react";
import {
  Badge as Badge7,
  Button as Button4,
  EmptyState as EmptyState6,
  RowButton,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  Skeleton as Skeleton3,
  StatusDot as StatusDot3
} from "@hermes/plugin-sdk";
import { jsx as jsx9, jsxs as jsxs8 } from "react/jsx-runtime";
function RequestList({
  sessionId,
  requests,
  totalCount,
  hasMore,
  isLoading,
  isLoadingMore,
  loadMoreError,
  selectedId,
  filter,
  toolCounts,
  collapsed,
  width = 280,
  onToggleCollapse,
  onFilterChange,
  onSelect,
  onRefresh,
  onLoadMore,
  onClearSession,
  isClearing
}) {
  const scrollRef = useRef2(null);
  const sentinelRef = useRef2(null);
  const [hoveredTool, setHoveredTool] = useState5(null);
  useEffect2(() => {
    setHoveredTool(null);
  }, [sessionId]);
  const maybeLoadMore = useCallback2(() => {
    if (!hasMore || isLoading || isLoadingMore || loadMoreError) return;
    onLoadMore(false);
  }, [hasMore, isLoading, isLoadingMore, loadMoreError, onLoadMore]);
  useEffect2(() => {
    const root = scrollRef.current;
    const target = sentinelRef.current;
    if (!root || !target || !hasMore || loadMoreError) return;
    if (typeof IntersectionObserver === "undefined") return;
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting)) {
          maybeLoadMore();
        }
      },
      { root, rootMargin: "120px" }
    );
    observer.observe(target);
    return () => observer.disconnect();
  }, [hasMore, loadMoreError, maybeLoadMore, requests.length]);
  const handleScroll = () => {
    setHoveredTool(null);
    const el = scrollRef.current;
    if (!el) return;
    if (el.scrollHeight - el.scrollTop - el.clientHeight < 120) {
      maybeLoadMore();
    }
  };
  const badgeCountLabel = filter === "all" ? String(totalCount || requests.length) : `${requests.length}${hasMore ? "+" : ""}/${totalCount || requests.length}`;
  if (collapsed) {
    return /* @__PURE__ */ jsxs8("div", { className: "lli-nosel", style: COLLAPSED_PANE_STYLE, children: [
      /* @__PURE__ */ jsx9(
        Button4,
        {
          variant: "ghost",
          size: "xs",
          title: "Expand Requests",
          onClick: onToggleCollapse,
          style: { width: 26, height: 26, padding: 0 },
          children: "\xBB"
        }
      ),
      /* @__PURE__ */ jsxs8(
        "div",
        {
          style: {
            writingMode: "vertical-rl",
            transform: "rotate(180deg)",
            fontSize: 11,
            fontWeight: 600,
            letterSpacing: "0.06em",
            color: "var(--ui-text-tertiary)",
            userSelect: "none"
          },
          children: [
            "REQUESTS (",
            badgeCountLabel,
            ")"
          ]
        }
      ),
      /* @__PURE__ */ jsx9("span", { style: { height: 20 } })
    ] });
  }
  const containerStyle = {
    ...PANE_COLUMN_STYLE,
    width,
    flexShrink: 0
  };
  if (!sessionId) {
    return /* @__PURE__ */ jsxs8("div", { style: containerStyle, children: [
      /* @__PURE__ */ jsxs8("div", { style: PANE_HEADER_STYLE, children: [
        /* @__PURE__ */ jsx9(
          "span",
          {
            style: {
              fontSize: 11,
              fontWeight: 600,
              letterSpacing: "0.05em",
              textTransform: "uppercase",
              color: "var(--ui-text-secondary)"
            },
            children: "Requests"
          }
        ),
        /* @__PURE__ */ jsx9(
          Button4,
          {
            variant: "ghost",
            size: "xs",
            title: "Collapse Requests",
            onClick: onToggleCollapse,
            style: { width: 22, padding: 0 },
            children: "\xAB"
          }
        )
      ] }),
      /* @__PURE__ */ jsx9(
        "div",
        {
          style: {
            flex: 1,
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
            padding: 16
          },
          children: /* @__PURE__ */ jsx9(
            EmptyState6,
            {
              title: "Select a session",
              description: "Pick a session from the left column to inspect its LLM requests."
            }
          )
        }
      )
    ] });
  }
  return /* @__PURE__ */ jsxs8("div", { style: containerStyle, children: [
    /* @__PURE__ */ jsxs8(
      "div",
      {
        style: {
          display: "flex",
          flexDirection: "column",
          gap: 6,
          padding: "8px 10px",
          borderBottom: "1px solid var(--ui-stroke-secondary)",
          flexShrink: 0
        },
        children: [
          /* @__PURE__ */ jsxs8(
            "div",
            {
              style: {
                display: "flex",
                alignItems: "center",
                justifyContent: "space-between",
                gap: 6
              },
              children: [
                /* @__PURE__ */ jsxs8("div", { style: { display: "flex", alignItems: "center", gap: 6 }, children: [
                  /* @__PURE__ */ jsx9(
                    "span",
                    {
                      style: {
                        fontSize: 11,
                        fontWeight: 600,
                        letterSpacing: "0.05em",
                        textTransform: "uppercase",
                        color: "var(--ui-text-secondary)"
                      },
                      children: "Requests"
                    }
                  ),
                  /* @__PURE__ */ jsx9(Badge7, { variant: "muted", size: "xs", children: badgeCountLabel })
                ] }),
                /* @__PURE__ */ jsx9("div", { style: { display: "flex", alignItems: "center", gap: 4 }, children: /* @__PURE__ */ jsx9(
                  Button4,
                  {
                    variant: "ghost",
                    size: "xs",
                    title: "Collapse Requests",
                    onClick: onToggleCollapse,
                    style: { width: 22, padding: 0 },
                    children: "\xAB"
                  }
                ) })
              ]
            }
          ),
          /* @__PURE__ */ jsxs8("div", { style: { display: "flex", alignItems: "center", justifyContent: "space-between", gap: 6 }, children: [
            /* @__PURE__ */ jsxs8(
              Select,
              {
                value: filter,
                onValueChange: (val) => onFilterChange(val),
                children: [
                  /* @__PURE__ */ jsx9(
                    SelectTrigger,
                    {
                      style: {
                        height: 26,
                        flex: 1,
                        minWidth: 0,
                        fontSize: 11,
                        overflow: "hidden"
                      },
                      children: /* @__PURE__ */ jsx9(SelectValue, { placeholder: "Filter" })
                    }
                  ),
                  /* @__PURE__ */ jsxs8(SelectContent, { children: [
                    /* @__PURE__ */ jsx9(SelectItem, { value: "all", children: "All" }),
                    /* @__PURE__ */ jsx9(SelectItem, { value: "ok", children: "OK" }),
                    /* @__PURE__ */ jsx9(SelectItem, { value: "error", children: "Error" }),
                    toolCounts.map((tool) => /* @__PURE__ */ jsxs8(SelectItem, { value: toToolFilterValue(tool.name), children: [
                      tool.name,
                      " (",
                      tool.count,
                      ")"
                    ] }, tool.name))
                  ] })
                ]
              }
            ),
            /* @__PURE__ */ jsxs8("div", { style: { display: "flex", alignItems: "center", gap: 4 }, children: [
              /* @__PURE__ */ jsx9(Button4, { variant: "outline", size: "xs", onClick: onRefresh, children: "Refresh" }),
              /* @__PURE__ */ jsx9(
                Button4,
                {
                  variant: "ghost",
                  size: "xs",
                  disabled: isClearing || requests.length === 0,
                  onClick: onClearSession,
                  children: "Clear"
                }
              )
            ] })
          ] })
        ]
      }
    ),
    /* @__PURE__ */ jsx9(
      "div",
      {
        ref: scrollRef,
        onScroll: handleScroll,
        className: "lli-scroll",
        style: { ...PANE_SCROLL_BODY_STYLE, padding: 8 },
        children: /* @__PURE__ */ jsxs8("div", { style: { display: "flex", flexDirection: "column", gap: 6 }, children: [
          isLoading && Array.from({ length: 8 }).map((_, idx) => /* @__PURE__ */ jsx9(Skeleton3, { className: "h-12 w-full rounded-md" }, idx)),
          !isLoading && requests.length === 0 && /* @__PURE__ */ jsx9(
            "div",
            {
              style: {
                padding: "32px 12px",
                textAlign: "center",
                fontSize: 12,
                color: "var(--ui-text-tertiary)"
              },
              children: "No requests match the current filter."
            }
          ),
          requests.map((req) => {
            const active = selectedId === req.id;
            const isError = req.status === "error";
            const toolCallCount = req.assistant_tool_call_count ?? 0;
            const toolName = req.assistant_tool_name?.trim() || null;
            const hasToolCalls = toolCallCount > 0 || toolName !== null;
            const seqNumber = req.session_seq ?? req.id;
            const auxLabel = req.aux_task ?? "aux";
            const toolLabel = toolName ? toolCallCount > 1 ? `${toolName} (+${toolCallCount - 1})` : toolName : `${toolCallCount} tool${toolCallCount > 1 ? "s" : ""}`;
            return /* @__PURE__ */ jsxs8(
              RowButton,
              {
                onClick: () => onSelect(req.id),
                className: "lli-row",
                style: {
                  display: "flex",
                  flexDirection: "column",
                  gap: 5,
                  width: "100%",
                  minWidth: 0,
                  overflow: "hidden",
                  borderRadius: 6,
                  border: active ? "1px solid var(--ui-accent)" : isError ? "1px solid rgba(239, 68, 68, 0.45)" : "1px solid var(--ui-stroke-secondary)",
                  backgroundColor: active ? "var(--ui-bg-quaternary)" : isError ? "rgba(239, 68, 68, 0.06)" : "transparent",
                  padding: "8px 10px",
                  textAlign: "left",
                  cursor: "pointer"
                },
                children: [
                  /* @__PURE__ */ jsxs8(
                    "div",
                    {
                      style: {
                        display: "flex",
                        alignItems: "center",
                        justifyContent: "space-between",
                        gap: 6,
                        width: "100%",
                        minWidth: 0
                      },
                      children: [
                        /* @__PURE__ */ jsxs8(
                          "div",
                          {
                            style: {
                              display: "flex",
                              alignItems: "center",
                              gap: 6,
                              minWidth: 0,
                              overflow: "hidden"
                            },
                            children: [
                              /* @__PURE__ */ jsx9(StatusDot3, { tone: isError ? "bad" : "good" }),
                              /* @__PURE__ */ jsxs8(
                                "span",
                                {
                                  style: {
                                    fontFamily: "var(--font-mono, ui-monospace, SFMono-Regular, Menlo, monospace)",
                                    fontSize: 12,
                                    fontWeight: 600,
                                    fontVariantNumeric: "tabular-nums",
                                    color: "var(--ui-text-primary)",
                                    flexShrink: 0,
                                    whiteSpace: "nowrap"
                                  },
                                  children: [
                                    "#",
                                    seqNumber
                                  ]
                                }
                              ),
                              /* @__PURE__ */ jsx9(
                                "span",
                                {
                                  style: {
                                    fontFamily: "var(--font-mono, ui-monospace, SFMono-Regular, Menlo, monospace)",
                                    fontSize: 11,
                                    fontVariantNumeric: "tabular-nums",
                                    color: "var(--ui-text-tertiary)",
                                    overflow: "hidden",
                                    textOverflow: "ellipsis",
                                    whiteSpace: "nowrap"
                                  },
                                  children: formatTimeClock(req.started_at ?? req.recorded_at)
                                }
                              )
                            ]
                          }
                        ),
                        /* @__PURE__ */ jsxs8(
                          "div",
                          {
                            style: {
                              display: "flex",
                              alignItems: "center",
                              gap: 4,
                              flexShrink: 0,
                              whiteSpace: "nowrap"
                            },
                            children: [
                              isError && /* @__PURE__ */ jsx9(Badge7, { variant: "destructive", size: "xs", children: req.status_code ?? "err" }),
                              /* @__PURE__ */ jsx9(
                                "span",
                                {
                                  style: {
                                    fontFamily: "var(--font-mono, ui-monospace, SFMono-Regular, Menlo, monospace)",
                                    fontSize: 11,
                                    fontVariantNumeric: "tabular-nums",
                                    color: "var(--ui-text-tertiary)"
                                  },
                                  children: formatDuration(req.duration_ms)
                                }
                              )
                            ]
                          }
                        )
                      ]
                    }
                  ),
                  /* @__PURE__ */ jsxs8(
                    "div",
                    {
                      style: {
                        display: "flex",
                        alignItems: "center",
                        justifyContent: "space-between",
                        gap: 6,
                        width: "100%",
                        minWidth: 0,
                        fontSize: 11,
                        fontVariantNumeric: "tabular-nums",
                        color: "var(--ui-text-tertiary)"
                      },
                      children: [
                        /* @__PURE__ */ jsxs8("span", { style: { flexShrink: 0, whiteSpace: "nowrap" }, children: [
                          "\u2B06",
                          formatTokens(req.input_tokens),
                          " \u2B07",
                          formatTokens(req.output_tokens)
                        ] }),
                        /* @__PURE__ */ jsxs8(
                          "div",
                          {
                            style: {
                              display: "flex",
                              alignItems: "center",
                              justifyContent: "flex-end",
                              gap: 4,
                              minWidth: 0,
                              overflow: "hidden"
                            },
                            children: [
                              req.is_auxiliary === 1 && /* @__PURE__ */ jsx9(
                                Badge7,
                                {
                                  variant: "warn",
                                  size: "xs",
                                  title: auxLabel,
                                  style: { maxWidth: "100%", minWidth: 0 },
                                  children: /* @__PURE__ */ jsx9(
                                    "span",
                                    {
                                      style: {
                                        display: "block",
                                        overflow: "hidden",
                                        textOverflow: "ellipsis",
                                        whiteSpace: "nowrap"
                                      },
                                      children: auxLabel
                                    }
                                  )
                                }
                              ),
                              hasToolCalls && /* @__PURE__ */ jsx9(
                                "span",
                                {
                                  tabIndex: toolName ? 0 : void 0,
                                  "aria-label": toolName ? `Tool ${toolName}: ${req.assistant_tool_args ?? "no arguments"}` : toolLabel,
                                  onMouseEnter: toolName ? (e) => {
                                    const r = e.currentTarget.getBoundingClientRect();
                                    setHoveredTool({
                                      name: toolName,
                                      args: req.assistant_tool_args ?? null,
                                      count: Math.max(1, toolCallCount),
                                      rect: {
                                        left: r.left,
                                        right: r.right,
                                        top: r.top,
                                        bottom: r.bottom
                                      }
                                    });
                                  } : void 0,
                                  onFocus: toolName ? (e) => {
                                    const r = e.currentTarget.getBoundingClientRect();
                                    setHoveredTool({
                                      name: toolName,
                                      args: req.assistant_tool_args ?? null,
                                      count: Math.max(1, toolCallCount),
                                      rect: {
                                        left: r.left,
                                        right: r.right,
                                        top: r.top,
                                        bottom: r.bottom
                                      }
                                    });
                                  } : void 0,
                                  onMouseLeave: () => setHoveredTool(null),
                                  onBlur: () => setHoveredTool(null),
                                  style: { display: "inline-flex", maxWidth: "100%", minWidth: 0 },
                                  children: /* @__PURE__ */ jsx9(
                                    Badge7,
                                    {
                                      variant: "warn",
                                      size: "xs",
                                      style: { maxWidth: "100%", minWidth: 0 },
                                      children: /* @__PURE__ */ jsx9(
                                        "span",
                                        {
                                          style: {
                                            display: "block",
                                            overflow: "hidden",
                                            textOverflow: "ellipsis",
                                            whiteSpace: "nowrap"
                                          },
                                          children: toolLabel
                                        }
                                      )
                                    }
                                  )
                                }
                              ),
                              req.finish_reason && !hasToolCalls && /* @__PURE__ */ jsx9(
                                "span",
                                {
                                  title: req.finish_reason,
                                  style: {
                                    minWidth: 0,
                                    overflow: "hidden",
                                    textOverflow: "ellipsis",
                                    whiteSpace: "nowrap"
                                  },
                                  children: req.finish_reason
                                }
                              )
                            ]
                          }
                        )
                      ]
                    }
                  )
                ]
              },
              req.id
            );
          }),
          hasMore && /* @__PURE__ */ jsx9(
            "div",
            {
              ref: sentinelRef,
              style: {
                padding: "8px 4px",
                textAlign: "center",
                fontSize: 11,
                color: "var(--ui-text-tertiary)"
              },
              children: isLoadingMore ? "Loading older requests..." : loadMoreError ? /* @__PURE__ */ jsxs8("div", { style: { display: "flex", alignItems: "center", justifyContent: "center", gap: 6 }, children: [
                /* @__PURE__ */ jsx9("span", { style: { color: "#ef4444" }, children: "Failed to load more." }),
                /* @__PURE__ */ jsx9(Button4, { variant: "outline", size: "xs", onClick: () => onLoadMore(true), children: "Retry" })
              ] }) : `Scroll to load more (${requests.length}/${totalCount})`
            }
          )
        ] })
      }
    ),
    hoveredTool && /* @__PURE__ */ jsxs8(
      "div",
      {
        role: "tooltip",
        style: {
          position: "fixed",
          left: typeof window !== "undefined" ? hoveredTool.rect.right + 8 + 380 <= window.innerWidth - 12 ? hoveredTool.rect.right + 8 : Math.max(12, window.innerWidth - 392) : hoveredTool.rect.right + 8,
          top: typeof window !== "undefined" ? Math.max(12, Math.min(hoveredTool.rect.top - 4, window.innerHeight - 240)) : hoveredTool.rect.top,
          width: 360,
          maxWidth: "calc(100vw - 24px)",
          maxHeight: 224,
          overflow: "hidden",
          pointerEvents: "none",
          zIndex: 9999,
          borderRadius: 8,
          border: "1px solid var(--ui-stroke-primary, var(--ui-stroke-secondary))",
          backgroundColor: "var(--ui-bg-primary, #18181b)",
          boxShadow: "0 8px 24px rgba(0, 0, 0, 0.28)",
          padding: "8px 10px"
        },
        children: [
          /* @__PURE__ */ jsxs8(
            "div",
            {
              style: {
                display: "flex",
                alignItems: "center",
                justifyContent: "space-between",
                gap: 8,
                marginBottom: 6,
                paddingBottom: 5,
                borderBottom: "1px solid var(--ui-stroke-secondary)"
              },
              children: [
                /* @__PURE__ */ jsxs8(
                  "span",
                  {
                    style: {
                      fontFamily: "var(--font-mono, ui-monospace, SFMono-Regular, Menlo, monospace)",
                      fontSize: 11.5,
                      fontWeight: 700,
                      color: "#d97706",
                      overflow: "hidden",
                      textOverflow: "ellipsis",
                      whiteSpace: "nowrap"
                    },
                    children: [
                      "Tool: ",
                      hoveredTool.name
                    ]
                  }
                ),
                hoveredTool.count > 1 && /* @__PURE__ */ jsxs8(
                  "span",
                  {
                    style: {
                      fontSize: 10,
                      color: "var(--ui-text-tertiary)",
                      flexShrink: 0
                    },
                    children: [
                      "last of ",
                      hoveredTool.count,
                      " calls"
                    ]
                  }
                )
              ]
            }
          ),
          /* @__PURE__ */ jsx9(
            "pre",
            {
              style: {
                margin: 0,
                maxHeight: 170,
                overflow: "hidden",
                whiteSpace: "pre-wrap",
                overflowWrap: "anywhere",
                fontFamily: "var(--font-mono, ui-monospace, SFMono-Regular, Menlo, monospace)",
                fontSize: 11,
                lineHeight: 1.45,
                color: "var(--ui-text-primary)"
              },
              children: hoveredTool.args || "(no arguments)"
            }
          )
        ]
      }
    )
  ] });
}

// components/SessionList.tsx
import { useMemo as useMemo4, useState as useState6 } from "react";
import {
  Badge as Badge8,
  Button as Button5,
  GlyphSpinner,
  RowButton as RowButton2,
  SearchField as SearchField2,
  Skeleton as Skeleton4,
  StatusDot as StatusDot4,
  relativeTime
} from "@hermes/plugin-sdk";
import { jsx as jsx10, jsxs as jsxs9 } from "react/jsx-runtime";
function SessionList({
  sessions,
  liveStatusBySession = {},
  selectedId,
  isLoading,
  collapsed,
  width = 240,
  showDiagnostics,
  onToggleCollapse,
  onToggleDiagnostics,
  onSelect
}) {
  const [searchQuery, setSearchQuery] = useState6("");
  const filteredSessions = useMemo4(() => {
    const q = searchQuery.trim().toLowerCase();
    if (!q) return sessions;
    return sessions.filter((s) => {
      const idMatch = (s.session_id || "").toLowerCase().includes(q);
      const titleMatch = (s.title || "").toLowerCase().includes(q);
      return idMatch || titleMatch;
    });
  }, [sessions, searchQuery]);
  if (collapsed) {
    return /* @__PURE__ */ jsxs9("div", { className: "lli-nosel", style: COLLAPSED_PANE_STYLE, children: [
      /* @__PURE__ */ jsx10(
        Button5,
        {
          variant: "ghost",
          size: "xs",
          title: "Expand Sessions",
          onClick: onToggleCollapse,
          style: { width: 26, height: 26, padding: 0 },
          children: "\xBB"
        }
      ),
      /* @__PURE__ */ jsxs9(
        "div",
        {
          style: {
            writingMode: "vertical-rl",
            transform: "rotate(180deg)",
            fontSize: 11,
            fontWeight: 600,
            letterSpacing: "0.06em",
            color: "var(--ui-text-tertiary)",
            userSelect: "none"
          },
          children: [
            "SESSIONS (",
            sessions.length,
            ")"
          ]
        }
      ),
      /* @__PURE__ */ jsx10(
        Button5,
        {
          variant: showDiagnostics ? "secondary" : "ghost",
          size: "xs",
          title: "Diagnostics",
          onClick: onToggleDiagnostics,
          style: { width: 28, height: 24, padding: 0, fontSize: 10 },
          children: "Diag"
        }
      )
    ] });
  }
  const isFiltered = searchQuery.trim().length > 0;
  return /* @__PURE__ */ jsxs9(
    "div",
    {
      style: {
        ...PANE_COLUMN_STYLE,
        width,
        flexShrink: 0
      },
      children: [
        /* @__PURE__ */ jsxs9(
          "div",
          {
            style: {
              display: "flex",
              flexDirection: "column",
              gap: 6,
              padding: "8px 10px",
              borderBottom: "1px solid var(--ui-stroke-secondary)",
              flexShrink: 0
            },
            children: [
              /* @__PURE__ */ jsxs9(
                "div",
                {
                  style: {
                    ...PANE_HEADER_STYLE,
                    padding: 0,
                    borderBottom: "none"
                  },
                  children: [
                    /* @__PURE__ */ jsxs9("div", { style: { display: "flex", alignItems: "center", gap: 6, minWidth: 0 }, children: [
                      /* @__PURE__ */ jsx10(
                        "span",
                        {
                          className: "lli-nosel",
                          style: {
                            fontSize: 11,
                            fontWeight: 600,
                            letterSpacing: "0.05em",
                            textTransform: "uppercase",
                            color: "var(--ui-text-secondary)"
                          },
                          children: "Sessions"
                        }
                      ),
                      /* @__PURE__ */ jsx10(Badge8, { variant: "muted", size: "xs", children: isFiltered ? `${filteredSessions.length}/${sessions.length}` : sessions.length })
                    ] }),
                    /* @__PURE__ */ jsxs9("div", { className: "lli-nosel", style: { display: "flex", alignItems: "center", gap: 4 }, children: [
                      /* @__PURE__ */ jsx10(
                        Button5,
                        {
                          variant: showDiagnostics ? "secondary" : "ghost",
                          size: "xs",
                          title: "Plugin Diagnostics & Logs",
                          onClick: onToggleDiagnostics,
                          children: "Diag"
                        }
                      ),
                      /* @__PURE__ */ jsx10(
                        Button5,
                        {
                          variant: "ghost",
                          size: "xs",
                          title: "Collapse Sessions",
                          onClick: onToggleCollapse,
                          style: { width: 22, padding: 0 },
                          children: "\xAB"
                        }
                      )
                    ] })
                  ]
                }
              ),
              /* @__PURE__ */ jsx10(
                SearchField2,
                {
                  placeholder: "Search title / session ID...",
                  value: searchQuery,
                  onChange: setSearchQuery,
                  onClear: () => setSearchQuery(""),
                  variant: "box"
                }
              )
            ]
          }
        ),
        /* @__PURE__ */ jsx10("div", { className: "lli-scroll", style: { ...PANE_SCROLL_BODY_STYLE, padding: 8 }, children: /* @__PURE__ */ jsxs9("div", { style: { display: "flex", flexDirection: "column", gap: 6 }, children: [
          isLoading && Array.from({ length: 6 }).map((_, idx) => /* @__PURE__ */ jsx10(Skeleton4, { className: "h-14 w-full rounded-md" }, idx)),
          !isLoading && filteredSessions.length === 0 && /* @__PURE__ */ jsx10(
            "div",
            {
              style: {
                padding: "24px 8px",
                textAlign: "center",
                fontSize: 12,
                color: "var(--ui-text-tertiary)"
              },
              children: isFiltered ? "No sessions match your search." : "No captured sessions yet. Send a message in Hermes to record requests."
            }
          ),
          filteredSessions.map((session) => {
            const active = selectedId === session.session_id;
            const shortId = session.session_id ? session.session_id.slice(0, 14) : "(no session)";
            const displayTitle = session.title?.trim() || shortId;
            const hasDistinctTitle = Boolean(session.title?.trim());
            const liveStatus = liveStatusBySession[session.session_id];
            const isRunning = liveStatus === "working" || liveStatus === "starting";
            const isWaiting = liveStatus === "waiting";
            return /* @__PURE__ */ jsxs9(
              RowButton2,
              {
                onClick: () => onSelect(session.session_id),
                className: "lli-row",
                style: {
                  display: "flex",
                  flexDirection: "column",
                  gap: 4,
                  width: "100%",
                  minWidth: 0,
                  overflow: "hidden",
                  borderRadius: 6,
                  border: active ? "1px solid var(--ui-accent)" : isRunning ? "1px solid rgba(59, 130, 246, 0.45)" : isWaiting ? "1px solid rgba(245, 158, 11, 0.45)" : "1px solid var(--ui-stroke-secondary)",
                  backgroundColor: active ? "var(--ui-bg-quaternary)" : isRunning ? "rgba(59, 130, 246, 0.05)" : isWaiting ? "rgba(245, 158, 11, 0.05)" : "transparent",
                  padding: "8px 10px",
                  textAlign: "left",
                  cursor: "pointer"
                },
                children: [
                  /* @__PURE__ */ jsxs9(
                    "div",
                    {
                      style: {
                        display: "flex",
                        alignItems: "center",
                        justifyContent: "space-between",
                        gap: 6,
                        width: "100%",
                        minWidth: 0
                      },
                      children: [
                        /* @__PURE__ */ jsxs9(
                          "div",
                          {
                            style: {
                              display: "flex",
                              alignItems: "center",
                              gap: 6,
                              minWidth: 0,
                              overflow: "hidden"
                            },
                            children: [
                              isRunning ? /* @__PURE__ */ jsx10(
                                "span",
                                {
                                  title: liveStatus === "starting" ? "Session starting" : "Session running",
                                  style: {
                                    display: "inline-flex",
                                    alignItems: "center",
                                    justifyContent: "center",
                                    width: 12,
                                    height: 12,
                                    color: "#3b82f6",
                                    flexShrink: 0
                                  },
                                  children: /* @__PURE__ */ jsx10(GlyphSpinner, {})
                                }
                              ) : isWaiting ? /* @__PURE__ */ jsx10(StatusDot4, { tone: "warn" }) : /* @__PURE__ */ jsx10(StatusDot4, { tone: session.error_count > 0 ? "bad" : "good" }),
                              /* @__PURE__ */ jsx10(
                                "span",
                                {
                                  title: hasDistinctTitle ? `${session.title} (${session.session_id})` : session.session_id,
                                  style: {
                                    overflow: "hidden",
                                    textOverflow: "ellipsis",
                                    whiteSpace: "nowrap",
                                    fontSize: 12,
                                    fontWeight: 600,
                                    color: "var(--ui-text-primary)",
                                    fontFamily: hasDistinctTitle ? void 0 : "var(--font-mono, ui-monospace, SFMono-Regular, Menlo, monospace)"
                                  },
                                  children: displayTitle
                                }
                              )
                            ]
                          }
                        ),
                        /* @__PURE__ */ jsxs9("div", { style: { display: "flex", alignItems: "center", gap: 4, flexShrink: 0 }, children: [
                          liveStatus === "working" && /* @__PURE__ */ jsx10(
                            Badge8,
                            {
                              variant: "default",
                              size: "xs",
                              style: { flexShrink: 0, whiteSpace: "nowrap" },
                              children: "running"
                            }
                          ),
                          liveStatus === "starting" && /* @__PURE__ */ jsx10(
                            Badge8,
                            {
                              variant: "muted",
                              size: "xs",
                              style: { flexShrink: 0, whiteSpace: "nowrap" },
                              children: "starting"
                            }
                          ),
                          liveStatus === "waiting" && /* @__PURE__ */ jsx10(
                            Badge8,
                            {
                              variant: "warn",
                              size: "xs",
                              style: { flexShrink: 0, whiteSpace: "nowrap" },
                              children: "waiting"
                            }
                          ),
                          session.platform && /* @__PURE__ */ jsx10(
                            Badge8,
                            {
                              variant: "outline",
                              size: "xs",
                              style: { flexShrink: 0, whiteSpace: "nowrap" },
                              children: session.platform
                            }
                          )
                        ] })
                      ]
                    }
                  ),
                  hasDistinctTitle && /* @__PURE__ */ jsx10(
                    "div",
                    {
                      title: session.session_id,
                      style: {
                        overflow: "hidden",
                        textOverflow: "ellipsis",
                        whiteSpace: "nowrap",
                        fontFamily: "var(--font-mono, ui-monospace, SFMono-Regular, Menlo, monospace)",
                        fontSize: 10,
                        color: "var(--ui-text-tertiary)"
                      },
                      children: shortId
                    }
                  ),
                  session.models.length > 0 && /* @__PURE__ */ jsxs9("div", { style: { display: "flex", flexWrap: "wrap", gap: 4 }, children: [
                    session.models.slice(0, 2).map((model) => /* @__PURE__ */ jsx10(
                      Badge8,
                      {
                        variant: "muted",
                        size: "xs",
                        style: {
                          maxWidth: 140,
                          overflow: "hidden",
                          textOverflow: "ellipsis",
                          whiteSpace: "nowrap"
                        },
                        children: model
                      },
                      model
                    )),
                    session.models.length > 2 && /* @__PURE__ */ jsxs9(Badge8, { variant: "muted", size: "xs", children: [
                      "+",
                      session.models.length - 2
                    ] })
                  ] }),
                  /* @__PURE__ */ jsxs9(
                    "div",
                    {
                      style: {
                        display: "flex",
                        alignItems: "center",
                        justifyContent: "space-between",
                        gap: 6,
                        width: "100%",
                        minWidth: 0,
                        fontSize: 11,
                        fontVariantNumeric: "tabular-nums",
                        color: "var(--ui-text-tertiary)"
                      },
                      children: [
                        /* @__PURE__ */ jsx10("span", { style: { flexShrink: 0, whiteSpace: "nowrap" }, children: session.request_count == null ? isWaiting ? "awaiting input" : "in progress" : `${session.request_count} req${session.error_count > 0 ? ` \xB7 ${session.error_count} err` : ""}` }),
                        /* @__PURE__ */ jsxs9(
                          "span",
                          {
                            style: {
                              minWidth: 0,
                              overflow: "hidden",
                              textOverflow: "ellipsis",
                              whiteSpace: "nowrap"
                            },
                            children: [
                              "\u2B06",
                              formatTokens(session.input_tokens),
                              " \u2B07",
                              formatTokens(session.output_tokens),
                              " \xB7",
                              " ",
                              session.last_at ? relativeTime(session.last_at * 1e3) : "\u2014"
                            ]
                          }
                        )
                      ]
                    }
                  )
                ]
              },
              session.session_id
            );
          })
        ] }) })
      ]
    }
  );
}

// components/InspectorPage.tsx
import { jsx as jsx11, jsxs as jsxs10 } from "react/jsx-runtime";
var MAX_REMEMBERED_SESSIONS = 100;
var DEFAULT_SESSIONS_WIDTH = 240;
var MIN_SESSIONS_WIDTH = 180;
var MAX_SESSIONS_WIDTH = 480;
var DEFAULT_REQUESTS_WIDTH = 280;
var MIN_REQUESTS_WIDTH = 220;
var MAX_REQUESTS_WIDTH = 520;
var MIN_DETAIL_WIDTH = 260;
var COLLAPSED_PANE_WIDTH = 36;
function loadPaneWidth(key, fallback, min, max) {
  try {
    const raw = getContext().storage.get(key, fallback);
    if (typeof raw === "number" && Number.isFinite(raw)) {
      return Math.max(min, Math.min(max, Math.round(raw)));
    }
  } catch {
  }
  return fallback;
}
function persistPaneWidth(key, value) {
  try {
    getContext().storage.set(key, value);
  } catch {
  }
}
function PaneResizer({
  label,
  width,
  minWidth,
  maxWidth,
  dragging,
  onStartDrag,
  onStep,
  onReset
}) {
  const handleKeyDown = (e) => {
    const step = e.shiftKey ? 40 : 16;
    if (e.key === "ArrowLeft") {
      e.preventDefault();
      onStep(-step);
    } else if (e.key === "ArrowRight") {
      e.preventDefault();
      onStep(step);
    } else if (e.key === "Home") {
      e.preventDefault();
      onReset();
    }
  };
  return /* @__PURE__ */ jsx11(
    "div",
    {
      role: "separator",
      "aria-orientation": "vertical",
      "aria-label": label,
      "aria-valuenow": width,
      "aria-valuemin": minWidth,
      "aria-valuemax": maxWidth,
      tabIndex: 0,
      className: "lli-resizer",
      "data-dragging": dragging ? "true" : void 0,
      onKeyDown: handleKeyDown,
      children: /* @__PURE__ */ jsx11(
        "div",
        {
          className: "lli-resizer-hit",
          title: "Drag to resize \xB7 Double-click to reset",
          onPointerDown: onStartDrag,
          onDoubleClick: onReset
        }
      )
    }
  );
}
function loadRememberedRequests() {
  try {
    const raw = getContext().storage.get("selectedRequestBySession", {});
    return raw && typeof raw === "object" && !Array.isArray(raw) ? raw : {};
  } catch {
    return {};
  }
}
function InspectorPage() {
  const queryClient = useQueryClient2();
  const { data: health, isLoading: healthLoading } = useHealth();
  useEffect3(() => {
    ensureInspectorStyles();
  }, []);
  const selectedBySessionRef = useRef3(loadRememberedRequests());
  const [selectedSessionId, setSelectedSessionId] = useState7(() => {
    try {
      return getContext().storage.get("lastSessionId", null);
    } catch {
      return null;
    }
  });
  const [selectedRequestId, setSelectedRequestId] = useState7(() => {
    if (!selectedSessionId) return null;
    return selectedBySessionRef.current[selectedSessionId] ?? null;
  });
  const [detailTab, setDetailTab] = useState7(() => {
    try {
      return parseDetailTab(getContext().storage.get("lastDetailTab", "chat"));
    } catch {
      return "chat";
    }
  });
  const [sessionsCollapsed, setSessionsCollapsed] = useState7(false);
  const [requestsCollapsed, setRequestsCollapsed] = useState7(false);
  const [sessionsWidth, setSessionsWidth] = useState7(
    () => loadPaneWidth("sessionsPaneWidth", DEFAULT_SESSIONS_WIDTH, MIN_SESSIONS_WIDTH, MAX_SESSIONS_WIDTH)
  );
  const [requestsWidth, setRequestsWidth] = useState7(
    () => loadPaneWidth("requestsPaneWidth", DEFAULT_REQUESTS_WIDTH, MIN_REQUESTS_WIDTH, MAX_REQUESTS_WIDTH)
  );
  const [draggingPane, setDraggingPane] = useState7(null);
  const [containerWidth, setContainerWidth] = useState7(0);
  const containerRef = useRef3(null);
  const dragCleanupRef = useRef3(null);
  const [showDiagnostics, setShowDiagnostics] = useState7(false);
  const [requestFilter, setRequestFilter] = useState7("all");
  useEffect3(() => () => dragCleanupRef.current?.(), []);
  const scopeKey = `${selectedSessionId ?? ""}:${requestFilter}`;
  const [pagingState, setPagingState] = useState7({
    scopeKey,
    requests: [],
    hasMore: null,
    error: false
  });
  const [loadingMore, setLoadingMore] = useState7(false);
  const rememberRequestForSession = useCallback3((sessionId, requestId) => {
    const next = { ...selectedBySessionRef.current };
    delete next[sessionId];
    next[sessionId] = requestId;
    const keys = Object.keys(next);
    if (keys.length > MAX_REMEMBERED_SESSIONS) {
      for (const staleKey of keys.slice(0, keys.length - MAX_REMEMBERED_SESSIONS)) {
        delete next[staleKey];
      }
    }
    selectedBySessionRef.current = next;
    try {
      getContext().storage.set("selectedRequestBySession", next);
    } catch {
    }
  }, []);
  const clearRememberedForSession = useCallback3((sessionId) => {
    const next = { ...selectedBySessionRef.current };
    delete next[sessionId];
    selectedBySessionRef.current = next;
    try {
      getContext().storage.set("selectedRequestBySession", next);
    } catch {
    }
  }, []);
  const backendDisabled = !healthLoading && health !== void 0 && !health.ok;
  const sessionsQuery = useSessions(!backendDisabled);
  const liveSessionsQuery = useLiveSessions(!backendDisabled);
  const [busyBySession, setBusyBySession] = useState7(() => {
    try {
      return host2.state?.busyBySession?.get?.() ?? {};
    } catch {
      return {};
    }
  });
  const liveRefreshTimerRef = useRef3(null);
  const scheduleLiveRefresh = useCallback3(() => {
    if (liveRefreshTimerRef.current != null) return;
    liveRefreshTimerRef.current = window.setTimeout(() => {
      liveRefreshTimerRef.current = null;
      void queryClient.invalidateQueries({ queryKey: queryKeys.liveSessions() });
    }, 120);
  }, [queryClient]);
  useEffect3(() => {
    const busyAtom = host2.state?.busyBySession;
    if (!busyAtom) return;
    try {
      setBusyBySession(busyAtom.get() ?? {});
    } catch {
    }
    if (typeof busyAtom.subscribe !== "function") return;
    return busyAtom.subscribe((next) => {
      setBusyBySession(next ?? {});
      scheduleLiveRefresh();
    });
  }, [scheduleLiveRefresh]);
  useEffect3(() => {
    if (typeof host2.onEvent !== "function") return;
    const LIVE_TRIGGER_EVENTS = /* @__PURE__ */ new Set([
      "message.start",
      "message.complete",
      "tool.start",
      "tool.complete",
      "session.info",
      "notification.show",
      "error"
    ]);
    return host2.onEvent("*", (event) => {
      const eventType = typeof event?.type === "string" ? event.type : "";
      if (LIVE_TRIGGER_EVENTS.has(eventType)) {
        scheduleLiveRefresh();
      }
    });
  }, [scheduleLiveRefresh]);
  useEffect3(() => {
    return () => {
      if (liveRefreshTimerRef.current != null) {
        window.clearTimeout(liveRefreshTimerRef.current);
        liveRefreshTimerRef.current = null;
      }
    };
  }, []);
  const dbSessions = sessionsQuery.data?.sessions ?? [];
  const liveSessions = liveSessionsQuery.data ?? [];
  const liveStatusBySession = useMemo5(
    () => resolveLiveStatusMap(liveSessions, busyBySession),
    [liveSessions, busyBySession]
  );
  const sessions = useMemo5(
    () => mergeLiveSessions(dbSessions, liveSessions, liveStatusBySession),
    [dbSessions, liveSessions, liveStatusBySession]
  );
  const backendUnavailable = backendDisabled || !healthLoading && !health?.ok && sessionsQuery.error != null;
  useEffect3(() => {
    const el = containerRef.current;
    if (!el || backendUnavailable) return;
    setContainerWidth(el.clientWidth);
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver((entries) => {
      for (const entry of entries) {
        setContainerWidth(Math.round(entry.contentRect.width));
      }
    });
    observer.observe(el);
    return () => observer.disconnect();
  }, [backendUnavailable]);
  useEffect3(() => {
    if (!selectedSessionId && sessions.length > 0) {
      const firstSid = sessions[0].session_id;
      setSelectedSessionId(firstSid);
      setSelectedRequestId(selectedBySessionRef.current[firstSid] ?? null);
    }
  }, [selectedSessionId, sessions]);
  const filters = useMemo5(() => {
    const parsed = parseRequestFilter(requestFilter);
    return {
      status: parsed.status,
      toolName: parsed.toolName,
      limit: 100
    };
  }, [requestFilter]);
  const requestsQuery = useRequests(selectedSessionId, filters, !backendDisabled);
  const clearMutation = useClearData();
  const activePaging = pagingState.scopeKey === scopeKey ? pagingState : null;
  const extraRequests = activePaging?.requests ?? [];
  const loadMoreError = Boolean(activePaging?.error);
  useEffect3(() => {
    if (!loadMoreError) return;
    const timer = window.setTimeout(() => {
      setPagingState((prev) => prev.scopeKey === scopeKey ? { ...prev, error: false } : prev);
    }, 5e3);
    return () => window.clearTimeout(timer);
  }, [loadMoreError, scopeKey]);
  const mergedRequests = useMemo5(() => {
    const head = requestsQuery.data?.requests ?? [];
    if (extraRequests.length === 0) return head;
    const seen = new Set(head.map((r) => r.id));
    return [...head, ...extraRequests.filter((r) => !seen.has(r.id))];
  }, [requestsQuery.data?.requests, extraRequests]);
  const hasMore = activePaging?.hasMore ?? Boolean(requestsQuery.data?.has_more);
  const totalCount = requestsQuery.data?.total_count ?? mergedRequests.length;
  const toolCounts = requestsQuery.data?.tool_counts ?? [];
  useEffect3(() => {
    if (!requestsQuery.data) return;
    setRequestFilter((prev) => {
      const next = reconcileRequestFilter(prev, requestsQuery.data?.tool_counts ?? []);
      return next === prev ? prev : next;
    });
  }, [requestsQuery.data]);
  useEffect3(() => {
    if (!selectedSessionId || requestsQuery.isLoading || !requestsQuery.data) return;
    if (mergedRequests.length === 0) {
      if (requestFilter === "all") {
        setSelectedRequestId(null);
      }
      return;
    }
    if (selectedRequestId == null) {
      const newestId = mergedRequests[0].id;
      setSelectedRequestId(newestId);
      rememberRequestForSession(selectedSessionId, newestId);
      return;
    }
    if (!hasMore && requestFilter === "all" && !mergedRequests.some((req) => req.id === selectedRequestId)) {
      const fallbackId = mergedRequests[0].id;
      setSelectedRequestId(fallbackId);
      rememberRequestForSession(selectedSessionId, fallbackId);
    }
  }, [
    selectedSessionId,
    requestsQuery.isLoading,
    requestsQuery.data,
    mergedRequests,
    selectedRequestId,
    hasMore,
    requestFilter,
    rememberRequestForSession
  ]);
  const effectiveWidths = useMemo5(() => {
    if (containerWidth <= 0) {
      return { sessions: sessionsWidth, requests: requestsWidth };
    }
    const sFixed = sessionsCollapsed ? COLLAPSED_PANE_WIDTH : 0;
    const rFixed = requestsCollapsed ? COLLAPSED_PANE_WIDTH : 0;
    const budget = Math.max(0, containerWidth - MIN_DETAIL_WIDTH - sFixed - rFixed);
    if (!sessionsCollapsed && !requestsCollapsed) {
      const total = sessionsWidth + requestsWidth;
      if (total <= budget || total === 0) {
        return { sessions: sessionsWidth, requests: requestsWidth };
      }
      const sTarget = Math.max(
        Math.min(MIN_SESSIONS_WIDTH, budget),
        Math.round(budget * sessionsWidth / total)
      );
      const rTarget = Math.max(0, budget - sTarget);
      return {
        sessions: Math.max(120, Math.min(sessionsWidth, sTarget)),
        requests: Math.max(140, Math.min(requestsWidth, rTarget))
      };
    }
    if (!sessionsCollapsed) {
      return {
        sessions: Math.min(sessionsWidth, Math.max(MIN_SESSIONS_WIDTH, budget)),
        requests: requestsWidth
      };
    }
    if (!requestsCollapsed) {
      return {
        sessions: sessionsWidth,
        requests: Math.min(requestsWidth, Math.max(MIN_REQUESTS_WIDTH, budget))
      };
    }
    return { sessions: sessionsWidth, requests: requestsWidth };
  }, [containerWidth, sessionsCollapsed, requestsCollapsed, sessionsWidth, requestsWidth]);
  if (backendUnavailable) {
    return /* @__PURE__ */ jsx11(
      "div",
      {
        style: {
          display: "flex",
          alignItems: "center",
          justifyContent: "center",
          width: "100%",
          height: "100%",
          padding: 24
        },
        children: /* @__PURE__ */ jsx11(
          EmptyState7,
          {
            title: "LLM Interceptor backend not enabled",
            description: "Run 'hermes plugins enable llm-interceptor' and restart the Hermes backend to start capturing requests."
          }
        )
      }
    );
  }
  const handleSelectSession = (sessionId) => {
    setSelectedSessionId(sessionId);
    setSelectedRequestId(selectedBySessionRef.current[sessionId] ?? null);
    setRequestFilter((prev) => prev.startsWith("tool:") ? "all" : prev);
    setShowDiagnostics(false);
    try {
      getContext().storage.set("lastSessionId", sessionId);
    } catch {
    }
  };
  const handleSelectRequest = (id) => {
    setSelectedRequestId(id);
    setShowDiagnostics(false);
    if (selectedSessionId) {
      rememberRequestForSession(selectedSessionId, id);
    }
  };
  const handleLoadMore = async (force = false) => {
    if (!selectedSessionId || mergedRequests.length === 0 || loadingMore || !hasMore) return;
    if (loadMoreError && !force) return;
    const targetScope = scopeKey;
    const oldest = mergedRequests[mergedRequests.length - 1];
    setLoadingMore(true);
    if (force) {
      setPagingState(
        (prev) => prev.scopeKey === targetScope ? { ...prev, error: false } : { scopeKey: targetScope, requests: [], hasMore: null, error: false }
      );
    }
    try {
      const page = await fetchRequests(selectedSessionId, { ...filters, beforeId: oldest.id });
      setPagingState((prev) => {
        const base = prev.scopeKey === targetScope ? prev.requests : [];
        return {
          scopeKey: targetScope,
          requests: [...base, ...page.requests],
          hasMore: page.has_more,
          error: false
        };
      });
    } catch (err) {
      setPagingState((prev) => ({
        scopeKey: targetScope,
        requests: prev.scopeKey === targetScope ? prev.requests : [],
        hasMore: prev.scopeKey === targetScope ? prev.hasMore : null,
        error: true
      }));
      host2.notifyError(err, "Failed to load older requests");
    } finally {
      setLoadingMore(false);
    }
  };
  const handleClearSession = () => {
    if (!selectedSessionId) return;
    const clearedSid = selectedSessionId;
    clearMutation.mutate(clearedSid, {
      onSuccess: () => {
        clearRememberedForSession(clearedSid);
        setSelectedRequestId(null);
        setPagingState({ scopeKey, requests: [], hasMore: null, error: false });
      },
      onError: (err) => host2.notifyError(err, "Failed to clear session logs")
    });
  };
  const selectedRequestSeq = selectedRequestId != null ? mergedRequests.find((req) => req.id === selectedRequestId)?.session_seq ?? null : null;
  const getSessionsBounds = (widthForRequests) => {
    const otherWidth = requestsCollapsed ? COLLAPSED_PANE_WIDTH : widthForRequests;
    const available = containerWidth > 0 ? Math.max(MIN_SESSIONS_WIDTH, containerWidth - otherWidth - MIN_DETAIL_WIDTH) : MAX_SESSIONS_WIDTH;
    return { min: MIN_SESSIONS_WIDTH, max: Math.min(MAX_SESSIONS_WIDTH, available) };
  };
  const getRequestsBounds = (widthForSessions) => {
    const otherWidth = sessionsCollapsed ? COLLAPSED_PANE_WIDTH : widthForSessions;
    const available = containerWidth > 0 ? Math.max(MIN_REQUESTS_WIDTH, containerWidth - otherWidth - MIN_DETAIL_WIDTH) : MAX_REQUESTS_WIDTH;
    return { min: MIN_REQUESTS_WIDTH, max: Math.min(MAX_REQUESTS_WIDTH, available) };
  };
  const reconcileOtherPane = (activePane) => {
    if (activePane === "sessions" && !requestsCollapsed && effectiveWidths.requests !== requestsWidth) {
      setRequestsWidth(effectiveWidths.requests);
      persistPaneWidth("requestsPaneWidth", effectiveWidths.requests);
    } else if (activePane === "requests" && !sessionsCollapsed && effectiveWidths.sessions !== sessionsWidth) {
      setSessionsWidth(effectiveWidths.sessions);
      persistPaneWidth("sessionsPaneWidth", effectiveWidths.sessions);
    }
  };
  const startPaneDrag = (pane) => (e) => {
    e.preventDefault();
    dragCleanupRef.current?.();
    const startX = e.clientX;
    const startWidth = pane === "sessions" ? effectiveWidths.sessions : effectiveWidths.requests;
    const otherCollapsed = pane === "sessions" ? requestsCollapsed : sessionsCollapsed;
    const otherDisplayed = pane === "sessions" ? effectiveWidths.requests : effectiveWidths.sessions;
    const otherStored = pane === "sessions" ? requestsWidth : sessionsWidth;
    const bounds = pane === "sessions" ? getSessionsBounds(effectiveWidths.requests) : getRequestsBounds(effectiveWidths.sessions);
    let latestWidth = startWidth;
    let reconciledOther = null;
    if (!otherCollapsed && otherDisplayed !== otherStored) {
      reconciledOther = otherDisplayed;
      if (pane === "sessions") {
        setRequestsWidth(otherDisplayed);
      } else {
        setSessionsWidth(otherDisplayed);
      }
    }
    const prevCursor = document.body.style.cursor;
    const prevUserSelect = document.body.style.userSelect;
    setDraggingPane(pane);
    document.body.style.cursor = "col-resize";
    document.body.style.userSelect = "none";
    const handleMove = (moveEvent) => {
      const next = Math.max(bounds.min, Math.min(bounds.max, Math.round(startWidth + (moveEvent.clientX - startX))));
      latestWidth = next;
      if (pane === "sessions") {
        setSessionsWidth(next);
      } else {
        setRequestsWidth(next);
      }
    };
    const cleanup = () => {
      window.removeEventListener("pointermove", handleMove);
      window.removeEventListener("pointerup", finish);
      window.removeEventListener("pointercancel", finish);
      window.removeEventListener("blur", finish);
      document.body.style.cursor = prevCursor;
      document.body.style.userSelect = prevUserSelect;
      dragCleanupRef.current = null;
    };
    const finish = () => {
      cleanup();
      setDraggingPane(null);
      persistPaneWidth(pane === "sessions" ? "sessionsPaneWidth" : "requestsPaneWidth", latestWidth);
      if (reconciledOther !== null) {
        persistPaneWidth(
          pane === "sessions" ? "requestsPaneWidth" : "sessionsPaneWidth",
          reconciledOther
        );
      }
    };
    dragCleanupRef.current = cleanup;
    window.addEventListener("pointermove", handleMove);
    window.addEventListener("pointerup", finish);
    window.addEventListener("pointercancel", finish);
    window.addEventListener("blur", finish);
  };
  const sessionsBounds = getSessionsBounds(effectiveWidths.requests);
  const requestsBounds = getRequestsBounds(effectiveWidths.sessions);
  const stepSessionsWidth = (delta) => {
    reconcileOtherPane("sessions");
    const next = Math.max(sessionsBounds.min, Math.min(sessionsBounds.max, effectiveWidths.sessions + delta));
    setSessionsWidth(next);
    persistPaneWidth("sessionsPaneWidth", next);
  };
  const stepRequestsWidth = (delta) => {
    reconcileOtherPane("requests");
    const next = Math.max(requestsBounds.min, Math.min(requestsBounds.max, effectiveWidths.requests + delta));
    setRequestsWidth(next);
    persistPaneWidth("requestsPaneWidth", next);
  };
  const resetSessionsWidth = () => {
    reconcileOtherPane("sessions");
    const next = Math.max(sessionsBounds.min, Math.min(sessionsBounds.max, DEFAULT_SESSIONS_WIDTH));
    setSessionsWidth(next);
    persistPaneWidth("sessionsPaneWidth", next);
  };
  const resetRequestsWidth = () => {
    reconcileOtherPane("requests");
    const next = Math.max(requestsBounds.min, Math.min(requestsBounds.max, DEFAULT_REQUESTS_WIDTH));
    setRequestsWidth(next);
    persistPaneWidth("requestsPaneWidth", next);
  };
  return /* @__PURE__ */ jsxs10(
    "div",
    {
      ref: containerRef,
      className: "lli-selectable",
      style: {
        display: "flex",
        flexDirection: "row",
        width: "100%",
        height: "100%",
        minHeight: 0,
        minWidth: 0,
        overflow: "hidden"
      },
      children: [
        /* @__PURE__ */ jsx11(
          SessionList,
          {
            sessions,
            liveStatusBySession,
            selectedId: selectedSessionId,
            isLoading: sessionsQuery.isLoading,
            collapsed: sessionsCollapsed,
            width: effectiveWidths.sessions,
            showDiagnostics,
            onToggleCollapse: () => setSessionsCollapsed((prev) => !prev),
            onToggleDiagnostics: () => setShowDiagnostics((prev) => !prev),
            onSelect: handleSelectSession
          }
        ),
        !sessionsCollapsed && /* @__PURE__ */ jsx11(
          PaneResizer,
          {
            label: "Resize sessions pane",
            width: effectiveWidths.sessions,
            minWidth: sessionsBounds.min,
            maxWidth: sessionsBounds.max,
            dragging: draggingPane === "sessions",
            onStartDrag: startPaneDrag("sessions"),
            onStep: stepSessionsWidth,
            onReset: resetSessionsWidth
          }
        ),
        /* @__PURE__ */ jsx11(
          RequestList,
          {
            sessionId: selectedSessionId,
            requests: mergedRequests,
            totalCount,
            hasMore,
            isLoading: requestsQuery.isLoading,
            isLoadingMore: loadingMore,
            loadMoreError,
            selectedId: selectedRequestId,
            filter: requestFilter,
            toolCounts,
            collapsed: requestsCollapsed,
            width: effectiveWidths.requests,
            onToggleCollapse: () => setRequestsCollapsed((prev) => !prev),
            onFilterChange: setRequestFilter,
            onSelect: handleSelectRequest,
            onRefresh: () => invalidateInspectorQueries(queryClient),
            onLoadMore: (force) => void handleLoadMore(force),
            onClearSession: handleClearSession,
            isClearing: clearMutation.isPending
          }
        ),
        !requestsCollapsed && /* @__PURE__ */ jsx11(
          PaneResizer,
          {
            label: "Resize requests pane",
            width: effectiveWidths.requests,
            minWidth: requestsBounds.min,
            maxWidth: requestsBounds.max,
            dragging: draggingPane === "requests",
            onStartDrag: startPaneDrag("requests"),
            onStep: stepRequestsWidth,
            onReset: resetRequestsWidth
          }
        ),
        /* @__PURE__ */ jsx11(
          "div",
          {
            style: {
              display: "flex",
              flexDirection: "column",
              flex: 1,
              minWidth: 0,
              minHeight: 0,
              overflow: "hidden"
            },
            children: showDiagnostics ? /* @__PURE__ */ jsx11(DiagnosticsView, { onClose: () => setShowDiagnostics(false) }) : /* @__PURE__ */ jsx11(
              RequestDetail,
              {
                requestId: selectedRequestId,
                requestSeq: selectedRequestSeq,
                tab: detailTab,
                onTabChange: setDetailTab
              }
            )
          }
        )
      ]
    }
  );
}

// components/StatusChip.tsx
import { Tip, cn, host as host3, useQueryClient as useQueryClient3 } from "@hermes/plugin-sdk";
import { useEffect as useEffect4 } from "react";
import { jsx as jsx12, jsxs as jsxs11 } from "react/jsx-runtime";
function StatusChip({
  subscribe
}) {
  const queryClient = useQueryClient3();
  const { data: health } = useHealth();
  const enabled = Boolean(health?.ok && health?.statusbar_chip !== false);
  const { data: stats } = useStats("24h", enabled);
  useEffect4(() => {
    if (!subscribe) return;
    return subscribe(() => invalidateInspectorQueries(queryClient));
  }, [queryClient, subscribe]);
  if (!enabled || !stats) {
    return null;
  }
  const inp = formatTokens(stats.totals.input_tokens);
  const out = formatTokens(stats.totals.output_tokens);
  return /* @__PURE__ */ jsx12(Tip, { label: `LLM Interceptor (24h): ${stats.totals.requests} requests, ${stats.totals.errors} errors`, children: /* @__PURE__ */ jsx12(
    "button",
    {
      type: "button",
      onClick: () => host3.navigate("/llm-interceptor"),
      className: cn(
        "inline-flex h-full items-center gap-1 rounded-none px-1.5 text-[0.6875rem] tabular-nums transition-colors",
        "text-(--ui-text-tertiary) hover:bg-(--chrome-action-hover) hover:text-(--ui-text-primary)"
      ),
      children: /* @__PURE__ */ jsxs11("span", { children: [
        "\u2B06",
        inp,
        " \u2B07",
        out
      ] })
    }
  ) });
}

// index.tsx
import { Fragment as Fragment2, jsx as jsx13, jsxs as jsxs12 } from "react/jsx-runtime";
function EventBridge({ onSubscribe }) {
  const queryClient = useQueryClient4();
  useEffect5(() => {
    return onSubscribe(() => invalidateInspectorQueries(queryClient));
  }, [queryClient, onSubscribe]);
  return null;
}
function InspectorRoot({
  subscribe
}) {
  return /* @__PURE__ */ jsxs12(Fragment2, { children: [
    /* @__PURE__ */ jsx13(EventBridge, { onSubscribe: subscribe }),
    /* @__PURE__ */ jsx13(InspectorPage, {})
  ] });
}
var plugin = {
  id: "llm-interceptor",
  name: "LLM Interceptor",
  description: "Inspect recorded Hermes LLM API requests, prompts, responses, and token usage.",
  defaultEnabled: false,
  register(ctx) {
    ctx.onDispose(bindContext(ctx));
    const listeners = /* @__PURE__ */ new Set();
    const notifyListeners = () => {
      for (const fn of listeners) fn();
    };
    ctx.onEvent("plugin.llm-interceptor.request.recorded", notifyListeners);
    ctx.onEvent("plugin.llm-interceptor.data.pruned", notifyListeners);
    const subscribe = (fn) => {
      listeners.add(fn);
      return () => {
        listeners.delete(fn);
      };
    };
    ctx.registerMany([
      {
        id: "page",
        area: ROUTES_AREA,
        data: { path: "/llm-interceptor" },
        render: () => /* @__PURE__ */ jsx13(InspectorRoot, { subscribe })
      },
      {
        id: "nav",
        area: SIDEBAR_NAV_AREA,
        order: 60,
        data: {
          path: "/llm-interceptor",
          label: "LLM Interceptor",
          codicon: "pulse"
        }
      },
      {
        id: "chip",
        area: STATUSBAR_AREAS.right,
        order: 70,
        render: () => /* @__PURE__ */ jsx13(StatusChip, { subscribe })
      },
      {
        id: "open",
        area: PALETTE_AREA,
        data: {
          id: "llm-interceptor.open",
          label: "Open LLM Interceptor",
          keywords: ["llm", "interceptor", "inspector", "requests", "prompts", "tokens"],
          run: () => host4.navigate("/llm-interceptor")
        }
      }
    ]);
  }
};
var index_default = plugin;
export {
  index_default as default
};
