// built from desktop-src/ — do not edit by hand

// index.tsx
import {
  PALETTE_AREA,
  ROUTES_AREA,
  SIDEBAR_NAV_AREA,
  STATUSBAR_AREAS,
  host as host3,
  useQueryClient as useQueryClient4
} from "@hermes/plugin-sdk";
import { useEffect as useEffect3 } from "react";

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
async function fetchSessions(limit = 200) {
  return getContext().rest(`/sessions?limit=${limit}`);
}
async function fetchRequests(sessionId, filters = {}) {
  const params = new URLSearchParams({ session_id: sessionId });
  if (filters.limit) params.set("limit", String(filters.limit));
  if (filters.beforeId) params.set("before_id", String(filters.beforeId));
  if (filters.status) params.set("status", filters.status);
  if (filters.q?.trim()) params.set("q", filters.q.trim());
  return getContext().rest(`/requests?${params.toString()}`);
}
async function fetchRequestDetail(id) {
  return getContext().rest(`/requests/${id}`);
}
async function fetchStats(window = "24h") {
  return getContext().rest(`/stats?window=${window}`);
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
import { useEffect, useMemo, useState as useState3 } from "react";
import { EmptyState as EmptyState3, GlyphSpinner, host, useQueryClient as useQueryClient2 } from "@hermes/plugin-sdk";

// queries.ts
import { useMutation, useQuery, useQueryClient } from "@hermes/plugin-sdk";
var INSPECTOR_ROOT_KEY = ["llm-interceptor"];
var queryKeys = {
  health: () => ["llm-interceptor", "health"],
  sessions: () => ["llm-interceptor", "sessions"],
  requests: (sessionId, filters) => ["llm-interceptor", "requests", sessionId, filters],
  request: (id) => ["llm-interceptor", "request", id],
  stats: (window) => ["llm-interceptor", "stats", window]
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
function useSessions(enabled = true) {
  return useQuery({
    queryKey: queryKeys.sessions(),
    queryFn: () => fetchSessions(200),
    enabled,
    refetchInterval: 5e3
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
function useStats(window = "24h", enabled = true) {
  return useQuery({
    queryKey: queryKeys.stats(window),
    queryFn: () => fetchStats(window),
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

// components/RequestDetail.tsx
import {
  Badge as Badge3,
  EmptyState,
  ScrollArea,
  Skeleton,
  StatusDot,
  Tabs,
  TabsList,
  TabsTrigger
} from "@hermes/plugin-sdk";

// components/JsonView.tsx
import { useState } from "react";
import { Badge, CopyButton } from "@hermes/plugin-sdk";
import { jsx, jsxs } from "react/jsx-runtime";
function JsonNode({ name, value, depth = 0 }) {
  const isArray = Array.isArray(value);
  const isObject = typeof value === "object" && value !== null && !isArray;
  const entries = isArray ? value.map((v, i) => [String(i), v]) : isObject ? Object.entries(value) : null;
  const defaultOpen = depth < 2 && (entries ? entries.length <= 50 : true);
  const [open, setOpen] = useState(defaultOpen);
  if (!entries) {
    const formatted = typeof value === "string" ? JSON.stringify(value) : value === null ? "null" : String(value);
    const colorClass = typeof value === "string" ? "text-emerald-600 dark:text-emerald-300" : typeof value === "number" ? "text-sky-600 dark:text-sky-300" : typeof value === "boolean" ? "text-amber-600 dark:text-amber-300" : "text-(--ui-text-tertiary)";
    return /* @__PURE__ */ jsxs("div", { className: "pl-3 font-mono text-[0.6875rem] leading-5", children: [
      name !== void 0 && /* @__PURE__ */ jsxs("span", { className: "text-(--ui-text-secondary)", children: [
        '"',
        name,
        '": '
      ] }),
      /* @__PURE__ */ jsx("span", { className: `break-all ${colorClass}`, children: formatted })
    ] });
  }
  const openBracket = isArray ? "[" : "{";
  const closeBracket = isArray ? "]" : "}";
  return /* @__PURE__ */ jsxs("div", { className: "pl-3 font-mono text-[0.6875rem] leading-5", children: [
    /* @__PURE__ */ jsxs(
      "button",
      {
        type: "button",
        className: "inline-flex items-center gap-1 text-left hover:underline",
        onClick: () => setOpen((prev) => !prev),
        children: [
          /* @__PURE__ */ jsx("span", { className: "text-(--ui-text-tertiary)", children: open ? "\u25BE" : "\u25B8" }),
          name !== void 0 && /* @__PURE__ */ jsxs("span", { className: "text-(--ui-text-secondary)", children: [
            '"',
            name,
            '": '
          ] }),
          /* @__PURE__ */ jsx("span", { className: "text-(--ui-text-tertiary)", children: open ? openBracket : `${openBracket} ${entries.length} ${isArray ? "items" : "keys"} ${closeBracket}` })
        ]
      }
    ),
    open && /* @__PURE__ */ jsxs("div", { className: "border-l border-(--ui-stroke-secondary) pl-2", children: [
      entries.map(([k, v]) => /* @__PURE__ */ jsx(JsonNode, { name: isArray ? void 0 : k, value: v, depth: depth + 1 }, k)),
      /* @__PURE__ */ jsx("div", { className: "pl-3 text-(--ui-text-tertiary)", children: closeBracket })
    ] })
  ] });
}
function JsonSection({ title, data }) {
  if (data == null) return null;
  const raw = JSON.stringify(data, null, 2);
  const keyCount = typeof data === "object" && data !== null ? Object.keys(data).length : 0;
  return /* @__PURE__ */ jsxs("div", { className: "rounded-md border border-(--ui-stroke-secondary) bg-(--ui-bg-secondary) p-2.5", children: [
    /* @__PURE__ */ jsxs("div", { className: "mb-2 flex items-center justify-between gap-2", children: [
      /* @__PURE__ */ jsxs("div", { className: "flex items-center gap-1.5", children: [
        /* @__PURE__ */ jsx("span", { className: "text-xs font-semibold text-(--ui-text-primary)", children: title }),
        /* @__PURE__ */ jsxs(Badge, { variant: "muted", size: "xs", children: [
          keyCount,
          " keys"
        ] })
      ] }),
      /* @__PURE__ */ jsx(CopyButton, { text: raw, label: "Copy JSON", showLabel: true, appearance: "inline" })
    ] }),
    /* @__PURE__ */ jsx("div", { className: "overflow-x-auto", children: /* @__PURE__ */ jsx(JsonNode, { value: data, depth: 0 }) })
  ] });
}
function JsonView({ requestJson, responseJson, usageJson, errorJson }) {
  return /* @__PURE__ */ jsxs("div", { className: "flex flex-col gap-3", children: [
    /* @__PURE__ */ jsx(JsonSection, { title: "Error", data: errorJson }),
    /* @__PURE__ */ jsx(JsonSection, { title: "Request", data: requestJson }),
    /* @__PURE__ */ jsx(JsonSection, { title: "Response", data: responseJson }),
    /* @__PURE__ */ jsx(JsonSection, { title: "Usage", data: usageJson })
  ] });
}

// components/MessageView.tsx
import { useState as useState2 } from "react";
import { Badge as Badge2, Button, cn } from "@hermes/plugin-sdk";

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
function extractBody(requestJson) {
  if (!isRecord(requestJson)) return { body: null, truncated: false };
  if (requestJson._truncated === true) {
    return { body: null, truncated: true };
  }
  if (isRecord(requestJson.body)) {
    const truncated = requestJson.body._truncated === true;
    return { body: requestJson.body, truncated };
  }
  return { body: requestJson, truncated: false };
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
    source
  };
}
function extractResponseMessage(responseJson) {
  if (!isRecord(responseJson)) return null;
  if (isRecord(responseJson.assistant_message)) {
    return normalizeWireMessage({ role: "assistant", ...responseJson.assistant_message }, "response");
  }
  if (Array.isArray(responseJson.choices) && isRecord(responseJson.choices[0])) {
    const msg = responseJson.choices[0].message;
    if (isRecord(msg)) return normalizeWireMessage(msg, "response");
  }
  if (Array.isArray(responseJson.content)) {
    return normalizeWireMessage({ role: "assistant", content: responseJson.content }, "response");
  }
  return null;
}
function normalizeConversation(requestJson, responseJson) {
  const { body, truncated } = extractBody(requestJson);
  if (!body) {
    const respMsg2 = extractResponseMessage(responseJson);
    return {
      recognized: Boolean(respMsg2),
      truncated,
      systemPrompt: null,
      messages: respMsg2 ? [respMsg2] : [],
      toolCount: 0
    };
  }
  let systemPrompt = null;
  if (typeof body.system === "string") {
    systemPrompt = body.system;
  } else if (Array.isArray(body.system)) {
    systemPrompt = parseContentBlocks(body.system).text || null;
  } else if (typeof body.instructions === "string") {
    systemPrompt = body.instructions;
  }
  const rawMessages = Array.isArray(body.messages) ? body.messages : Array.isArray(body.input) ? body.input : typeof body.input === "string" ? [{ role: "user", content: body.input }] : null;
  const normalized = [];
  let recognized = false;
  if (rawMessages) {
    recognized = true;
    for (const item of rawMessages) {
      const msg = normalizeWireMessage(item, "request");
      if (!msg) continue;
      if (msg.role === "system" && !systemPrompt && msg.text) {
        systemPrompt = msg.text;
        continue;
      }
      normalized.push(msg);
    }
  }
  const respMsg = extractResponseMessage(responseJson);
  if (respMsg) {
    recognized = true;
    normalized.push(respMsg);
  }
  const toolCount = Array.isArray(body.tools) ? body.tools.length : 0;
  return {
    recognized,
    truncated,
    systemPrompt,
    messages: normalized,
    toolCount
  };
}

// components/MessageView.tsx
import { jsx as jsx2, jsxs as jsxs2 } from "react/jsx-runtime";
var COLLAPSE_THRESHOLD = 2e3;
function CollapsibleText({ text, className }) {
  const [expanded, setExpanded] = useState2(false);
  const needsFold = text.length > COLLAPSE_THRESHOLD;
  const shown = needsFold && !expanded ? `${text.slice(0, COLLAPSE_THRESHOLD)}...` : text;
  return /* @__PURE__ */ jsxs2("div", { children: [
    /* @__PURE__ */ jsx2("div", { className: cn("text-xs leading-relaxed break-words whitespace-pre-wrap", className), children: shown }),
    needsFold && /* @__PURE__ */ jsx2(
      Button,
      {
        variant: "ghost",
        size: "xs",
        className: "mt-1 h-5 px-1.5 text-[0.6875rem]",
        onClick: () => setExpanded((prev) => !prev),
        children: expanded ? "Collapse" : `Show all (${text.length} chars)`
      }
    )
  ] });
}
function MessageCard({ msg }) {
  const [openToolArgs, setOpenToolArgs] = useState2({});
  const [openThinking, setOpenThinking] = useState2(false);
  const roleStyle = msg.role === "user" ? "ml-6 border-(--ui-accent)/35 bg-(--ui-accent)/8" : msg.role === "tool" ? "border-(--ui-stroke-secondary) bg-(--ui-bg-quaternary)/50" : "mr-6 border-(--ui-stroke-secondary) bg-(--ui-bg-secondary)";
  return /* @__PURE__ */ jsxs2("div", { className: cn("rounded-md border p-2.5", roleStyle), children: [
    /* @__PURE__ */ jsxs2("div", { className: "mb-1.5 flex items-center justify-between gap-2", children: [
      /* @__PURE__ */ jsxs2("div", { className: "flex items-center gap-1.5", children: [
        /* @__PURE__ */ jsx2(Badge2, { variant: msg.role === "user" ? "default" : "muted", size: "xs", children: msg.role }),
        msg.toolCallId && /* @__PURE__ */ jsx2("span", { className: "font-mono text-[0.65rem] text-(--ui-text-tertiary)", children: msg.toolCallId })
      ] }),
      msg.source === "response" && /* @__PURE__ */ jsx2(Badge2, { variant: "success", size: "xs", children: "response" })
    ] }),
    msg.thinking && /* @__PURE__ */ jsxs2("div", { className: "mb-2 rounded border border-(--ui-stroke-secondary) bg-(--ui-bg-quaternary)/40 px-2 py-1.5", children: [
      /* @__PURE__ */ jsx2(
        "button",
        {
          type: "button",
          className: "text-[0.6875rem] font-medium text-(--ui-text-tertiary) hover:text-(--ui-text-primary)",
          onClick: () => setOpenThinking((prev) => !prev),
          children: openThinking ? "\u25BE Thinking" : `\u25B8 Thinking (${msg.thinking.length} chars)`
        }
      ),
      openThinking && /* @__PURE__ */ jsx2(CollapsibleText, { text: msg.thinking, className: "mt-1 text-(--ui-text-secondary)" })
    ] }),
    msg.text && /* @__PURE__ */ jsx2(CollapsibleText, { text: msg.text, className: "text-(--ui-text-primary)" }),
    msg.toolCalls && msg.toolCalls.length > 0 && /* @__PURE__ */ jsx2("div", { className: "mt-2 flex flex-col gap-1.5", children: msg.toolCalls.map((tc, idx) => {
      const isOpen = Boolean(openToolArgs[idx]);
      return /* @__PURE__ */ jsxs2(
        "div",
        {
          className: "rounded border border-(--ui-stroke-secondary) bg-(--ui-bg-quaternary)/40 px-2 py-1.5",
          children: [
            /* @__PURE__ */ jsxs2(
              "button",
              {
                type: "button",
                className: "flex w-full items-center justify-between text-left text-xs font-medium text-(--ui-text-primary)",
                onClick: () => setOpenToolArgs((prev) => ({ ...prev, [idx]: !prev[idx] })),
                children: [
                  /* @__PURE__ */ jsxs2("span", { className: "font-mono", children: [
                    isOpen ? "\u25BE" : "\u25B8",
                    " ",
                    tc.name
                  ] }),
                  tc.id && /* @__PURE__ */ jsx2("span", { className: "font-mono text-[0.65rem] text-(--ui-text-tertiary)", children: tc.id })
                ]
              }
            ),
            isOpen && /* @__PURE__ */ jsx2("pre", { className: "mt-1.5 overflow-x-auto font-mono text-[0.6875rem] text-(--ui-text-secondary)", children: typeof tc.args === "string" ? tc.args : JSON.stringify(tc.args, null, 2) })
          ]
        },
        `${tc.name}-${idx}`
      );
    }) }),
    msg.toolResults && msg.toolResults.length > 0 && /* @__PURE__ */ jsx2("div", { className: "mt-2 flex flex-col gap-1.5", children: msg.toolResults.map((tr, idx) => /* @__PURE__ */ jsxs2(
      "div",
      {
        className: "rounded border border-(--ui-stroke-secondary) bg-(--ui-bg-quaternary)/30 px-2 py-1.5",
        children: [
          /* @__PURE__ */ jsxs2("div", { className: "mb-1 flex items-center gap-1.5 text-[0.6875rem] text-(--ui-text-tertiary)", children: [
            /* @__PURE__ */ jsx2(Badge2, { variant: tr.isError ? "destructive" : "outline", size: "xs", children: "tool_result" }),
            tr.toolUseId && /* @__PURE__ */ jsx2("span", { className: "font-mono", children: tr.toolUseId })
          ] }),
          /* @__PURE__ */ jsx2(CollapsibleText, { text: tr.content, className: "font-mono text-[0.6875rem]" })
        ]
      },
      `${tr.toolUseId ?? "res"}-${idx}`
    )) })
  ] });
}
function MessageView({ requestJson, responseJson }) {
  const [showSystem, setShowSystem] = useState2(false);
  const parsed = normalizeConversation(requestJson, responseJson);
  return /* @__PURE__ */ jsxs2("div", { className: "flex flex-col gap-2.5", children: [
    parsed.truncated && /* @__PURE__ */ jsx2("div", { className: "rounded-md border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-xs text-(--ui-text-primary)", children: "Payload was truncated upstream by Hermes (HERMES_PLUGIN_PAYLOAD_MAX_CHARS). Check Raw tab for the truncated preview or increase HERMES_PLUGIN_PAYLOAD_MAX_CHARS in ~/.hermes/.env." }),
    parsed.systemPrompt && /* @__PURE__ */ jsxs2("div", { className: "rounded-md border border-(--ui-stroke-secondary) bg-(--ui-bg-quaternary)/50 px-3 py-2", children: [
      /* @__PURE__ */ jsxs2(
        "button",
        {
          type: "button",
          className: "flex w-full items-center justify-between text-left text-xs font-medium text-(--ui-text-secondary)",
          onClick: () => setShowSystem((prev) => !prev),
          children: [
            /* @__PURE__ */ jsx2("span", { children: showSystem ? "\u25BE System Prompt" : "\u25B8 System Prompt" }),
            /* @__PURE__ */ jsxs2("span", { className: "text-[0.6875rem] tabular-nums text-(--ui-text-tertiary)", children: [
              parsed.systemPrompt.length,
              " chars \xB7 ",
              parsed.toolCount,
              " tools"
            ] })
          ]
        }
      ),
      showSystem && /* @__PURE__ */ jsx2(
        CollapsibleText,
        {
          text: parsed.systemPrompt,
          className: "mt-2 text-(--ui-text-primary)"
        }
      )
    ] }),
    !parsed.recognized && /* @__PURE__ */ jsxs2("div", { className: "rounded-md border border-(--ui-stroke-secondary) p-3 text-xs text-(--ui-text-secondary)", children: [
      /* @__PURE__ */ jsx2("div", { className: "mb-2 font-medium", children: "Unrecognized message payload shape \u2014 inspect the Raw tab for full JSON." }),
      /* @__PURE__ */ jsx2("pre", { className: "overflow-x-auto font-mono text-[0.6875rem] text-(--ui-text-tertiary)", children: JSON.stringify({ request: requestJson, response: responseJson }, null, 2) })
    ] }),
    parsed.messages.map((msg, idx) => /* @__PURE__ */ jsx2(MessageCard, { msg }, idx))
  ] });
}

// components/UsageView.tsx
import { jsx as jsx3, jsxs as jsxs3 } from "react/jsx-runtime";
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
  return /* @__PURE__ */ jsxs3("div", { className: "flex flex-col gap-3 text-xs", children: [
    /* @__PURE__ */ jsxs3("div", { className: "grid grid-cols-2 gap-2 sm:grid-cols-4", children: [
      /* @__PURE__ */ jsxs3("div", { className: "rounded-md border border-(--ui-stroke-secondary) p-2.5", children: [
        /* @__PURE__ */ jsx3("div", { className: "text-[0.6875rem] text-(--ui-text-tertiary)", children: "Input Tokens" }),
        /* @__PURE__ */ jsx3("div", { className: "mt-0.5 text-sm font-semibold tabular-nums", children: formatTokens(detail.input_tokens) })
      ] }),
      /* @__PURE__ */ jsxs3("div", { className: "rounded-md border border-(--ui-stroke-secondary) p-2.5", children: [
        /* @__PURE__ */ jsx3("div", { className: "text-[0.6875rem] text-(--ui-text-tertiary)", children: "Output Tokens" }),
        /* @__PURE__ */ jsx3("div", { className: "mt-0.5 text-sm font-semibold tabular-nums", children: formatTokens(detail.output_tokens) })
      ] }),
      /* @__PURE__ */ jsxs3("div", { className: "rounded-md border border-(--ui-stroke-secondary) p-2.5", children: [
        /* @__PURE__ */ jsx3("div", { className: "text-[0.6875rem] text-(--ui-text-tertiary)", children: "Duration" }),
        /* @__PURE__ */ jsx3("div", { className: "mt-0.5 text-sm font-semibold tabular-nums", children: formatDuration(detail.duration_ms) })
      ] }),
      /* @__PURE__ */ jsxs3("div", { className: "rounded-md border border-(--ui-stroke-secondary) p-2.5", children: [
        /* @__PURE__ */ jsx3("div", { className: "text-[0.6875rem] text-(--ui-text-tertiary)", children: "TTFT" }),
        /* @__PURE__ */ jsx3("div", { className: "mt-0.5 text-sm font-semibold tabular-nums", children: formatDuration(ttftMs) })
      ] })
    ] }),
    /* @__PURE__ */ jsxs3("div", { className: "rounded-md border border-(--ui-stroke-secondary) p-3", children: [
      /* @__PURE__ */ jsxs3("div", { className: "mb-1.5 flex justify-between text-[0.6875rem] text-(--ui-text-secondary)", children: [
        /* @__PURE__ */ jsxs3("span", { children: [
          "Input (",
          inPct,
          "%)"
        ] }),
        /* @__PURE__ */ jsxs3("span", { children: [
          "Output (",
          outPct,
          "%)"
        ] })
      ] }),
      /* @__PURE__ */ jsxs3("div", { className: "flex h-2.5 w-full overflow-hidden rounded-full bg-(--ui-bg-quaternary)", children: [
        /* @__PURE__ */ jsx3("div", { className: "h-full bg-(--ui-accent)", style: { width: `${inPct}%` } }),
        /* @__PURE__ */ jsx3("div", { className: "h-full bg-emerald-500/80", style: { width: `${outPct}%` } })
      ] })
    ] }),
    /* @__PURE__ */ jsxs3("div", { className: "grid grid-cols-2 gap-2 rounded-md border border-(--ui-stroke-secondary) p-3 text-[0.6875rem]", children: [
      /* @__PURE__ */ jsxs3("div", { children: [
        /* @__PURE__ */ jsx3("span", { className: "text-(--ui-text-tertiary)", children: "Finish Reason: " }),
        /* @__PURE__ */ jsx3("span", { className: "font-mono", children: detail.finish_reason ?? "\u2014" })
      ] }),
      /* @__PURE__ */ jsxs3("div", { children: [
        /* @__PURE__ */ jsx3("span", { className: "text-(--ui-text-tertiary)", children: "Retries: " }),
        /* @__PURE__ */ jsx3("span", { className: "font-mono", children: detail.retry_count ?? 0 })
      ] }),
      /* @__PURE__ */ jsxs3("div", { children: [
        /* @__PURE__ */ jsx3("span", { className: "text-(--ui-text-tertiary)", children: "Messages / Tools: " }),
        /* @__PURE__ */ jsxs3("span", { className: "font-mono", children: [
          detail.message_count ?? "\u2014",
          " / ",
          detail.tool_count ?? "\u2014"
        ] })
      ] }),
      /* @__PURE__ */ jsxs3("div", { children: [
        /* @__PURE__ */ jsx3("span", { className: "text-(--ui-text-tertiary)", children: "Approx Pre Tokens: " }),
        /* @__PURE__ */ jsx3("span", { className: "font-mono", children: formatTokens(detail.approx_input_tokens) })
      ] }),
      /* @__PURE__ */ jsxs3("div", { children: [
        /* @__PURE__ */ jsx3("span", { className: "text-(--ui-text-tertiary)", children: "Input / Msg: " }),
        /* @__PURE__ */ jsx3("span", { className: "font-mono", children: formatTokens(tokensPerMessage) })
      ] }),
      /* @__PURE__ */ jsxs3("div", { children: [
        /* @__PURE__ */ jsx3("span", { className: "text-(--ui-text-tertiary)", children: "Output / Tool Call: " }),
        /* @__PURE__ */ jsx3("span", { className: "font-mono", children: formatTokens(tokensPerTool) })
      ] })
    ] }),
    usageEntries.length > 0 && /* @__PURE__ */ jsxs3("div", { className: "rounded-md border border-(--ui-stroke-secondary) p-3", children: [
      /* @__PURE__ */ jsx3("div", { className: "mb-2 text-xs font-semibold text-(--ui-text-primary)", children: "Raw Usage Fields" }),
      /* @__PURE__ */ jsx3("div", { className: "grid grid-cols-2 gap-x-4 gap-y-1 font-mono text-[0.6875rem]", children: usageEntries.map(([k, v]) => /* @__PURE__ */ jsxs3("div", { className: "flex items-center justify-between border-b border-(--ui-stroke-secondary)/50 py-0.5", children: [
        /* @__PURE__ */ jsx3("span", { className: "truncate text-(--ui-text-tertiary)", children: k }),
        /* @__PURE__ */ jsx3("span", { className: "text-(--ui-text-primary)", children: typeof v === "object" && v !== null ? JSON.stringify(v) : String(v) })
      ] }, k)) })
    ] })
  ] });
}

// components/RequestDetail.tsx
import { jsx as jsx4, jsxs as jsxs4 } from "react/jsx-runtime";
function RequestDetail({ requestId, tab, onTabChange }) {
  const { data, isLoading, error } = useRequestDetail(requestId);
  if (requestId == null) {
    return /* @__PURE__ */ jsx4("div", { className: "flex h-full items-center justify-center p-6", children: /* @__PURE__ */ jsx4(
      EmptyState,
      {
        title: "Select a request",
        description: "Pick any request in the middle pane to inspect prompts, raw JSON, and token usage."
      }
    ) });
  }
  if (isLoading) {
    return /* @__PURE__ */ jsxs4("div", { className: "flex h-full flex-col gap-3 p-4", children: [
      /* @__PURE__ */ jsx4(Skeleton, { className: "h-8 w-full" }),
      /* @__PURE__ */ jsx4(Skeleton, { className: "h-24 w-full" }),
      /* @__PURE__ */ jsx4(Skeleton, { className: "h-48 w-full" })
    ] });
  }
  if (error || !data) {
    return /* @__PURE__ */ jsx4("div", { className: "flex h-full items-center justify-center p-6", children: /* @__PURE__ */ jsx4(
      EmptyState,
      {
        title: "Request unavailable",
        description: "The selected request could not be loaded (it may have been pruned)."
      }
    ) });
  }
  const handleTab = (next) => {
    const valid = next === "raw" || next === "usage" ? next : "chat";
    onTabChange(valid);
    try {
      getContext().storage.set("lastDetailTab", valid);
    } catch {
    }
  };
  const isError = data.status === "error";
  return /* @__PURE__ */ jsxs4("div", { className: "flex h-full flex-col", children: [
    /* @__PURE__ */ jsxs4("div", { className: "flex flex-wrap items-center justify-between gap-2 border-b border-(--ui-stroke-secondary) px-3 py-2", children: [
      /* @__PURE__ */ jsxs4("div", { className: "flex min-w-0 items-center gap-1.5 text-xs", children: [
        /* @__PURE__ */ jsx4(StatusDot, { tone: isError ? "bad" : "good" }),
        /* @__PURE__ */ jsxs4("span", { className: "font-mono text-(--ui-text-tertiary)", children: [
          "#",
          data.id
        ] }),
        /* @__PURE__ */ jsx4("span", { className: "truncate font-medium text-(--ui-text-primary)", children: data.response_model ?? data.model ?? "unknown" }),
        data.provider && /* @__PURE__ */ jsx4(Badge3, { variant: "outline", size: "xs", children: data.provider }),
        data.api_mode && /* @__PURE__ */ jsx4(Badge3, { variant: "muted", size: "xs", children: data.api_mode })
      ] }),
      /* @__PURE__ */ jsxs4("div", { className: "flex items-center gap-2 text-[0.6875rem] tabular-nums text-(--ui-text-tertiary)", children: [
        /* @__PURE__ */ jsxs4("span", { children: [
          "\u2B06",
          formatTokens(data.input_tokens),
          " \u2B07",
          formatTokens(data.output_tokens)
        ] }),
        /* @__PURE__ */ jsx4("span", { children: formatDuration(data.duration_ms) })
      ] })
    ] }),
    /* @__PURE__ */ jsxs4(Tabs, { value: tab, onValueChange: handleTab, className: "flex min-h-0 flex-1 flex-col gap-0", children: [
      /* @__PURE__ */ jsx4("div", { className: "border-b border-(--ui-stroke-secondary) px-3 py-1.5", children: /* @__PURE__ */ jsxs4(TabsList, { className: "h-7", children: [
        /* @__PURE__ */ jsx4(TabsTrigger, { value: "chat", className: "h-5 px-2.5 text-xs", children: "Chat" }),
        /* @__PURE__ */ jsx4(TabsTrigger, { value: "raw", className: "h-5 px-2.5 text-xs", children: "Raw JSON" }),
        /* @__PURE__ */ jsx4(TabsTrigger, { value: "usage", className: "h-5 px-2.5 text-xs", children: "Usage" })
      ] }) }),
      /* @__PURE__ */ jsx4(ScrollArea, { className: "flex-1", children: /* @__PURE__ */ jsxs4("div", { className: "p-3", children: [
        tab === "chat" && /* @__PURE__ */ jsx4(MessageView, { requestJson: data.request_json, responseJson: data.response_json }),
        tab === "raw" && /* @__PURE__ */ jsx4(
          JsonView,
          {
            requestJson: data.request_json,
            responseJson: data.response_json,
            usageJson: data.usage_json,
            errorJson: data.error_json
          }
        ),
        tab === "usage" && /* @__PURE__ */ jsx4(UsageView, { detail: data })
      ] }) })
    ] })
  ] });
}

// components/RequestList.tsx
import {
  Badge as Badge4,
  Button as Button2,
  EmptyState as EmptyState2,
  RowButton,
  ScrollArea as ScrollArea2,
  SearchField,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  Skeleton as Skeleton2,
  StatusDot as StatusDot2,
  cn as cn2
} from "@hermes/plugin-sdk";
import { jsx as jsx5, jsxs as jsxs5 } from "react/jsx-runtime";
function RequestList({
  sessionId,
  requests,
  hasMore,
  isLoading,
  isLoadingMore,
  selectedId,
  statusFilter,
  searchQuery,
  onStatusChange,
  onSearchChange,
  onSelect,
  onRefresh,
  onLoadMore,
  onClearSession,
  isClearing
}) {
  if (!sessionId) {
    return /* @__PURE__ */ jsx5("div", { className: "flex h-full items-center justify-center border-r border-(--ui-stroke-secondary) p-4", children: /* @__PURE__ */ jsx5(
      EmptyState2,
      {
        title: "Select a session",
        description: "Pick a session from the left column to inspect its LLM requests."
      }
    ) });
  }
  return /* @__PURE__ */ jsxs5("div", { className: "flex h-full flex-col border-r border-(--ui-stroke-secondary)", children: [
    /* @__PURE__ */ jsxs5("div", { className: "flex flex-wrap items-center gap-2 border-b border-(--ui-stroke-secondary) px-3 py-2", children: [
      /* @__PURE__ */ jsx5("div", { className: "min-w-36 flex-1", children: /* @__PURE__ */ jsx5(
        SearchField,
        {
          placeholder: "Filter model / request id...",
          value: searchQuery,
          onChange: onSearchChange,
          onClear: () => onSearchChange(""),
          variant: "box"
        }
      ) }),
      /* @__PURE__ */ jsxs5(
        Select,
        {
          value: statusFilter,
          onValueChange: (val) => onStatusChange(val),
          children: [
            /* @__PURE__ */ jsx5(SelectTrigger, { className: "h-7 w-24 text-xs", children: /* @__PURE__ */ jsx5(SelectValue, { placeholder: "Status" }) }),
            /* @__PURE__ */ jsxs5(SelectContent, { children: [
              /* @__PURE__ */ jsx5(SelectItem, { value: "all", children: "All" }),
              /* @__PURE__ */ jsx5(SelectItem, { value: "ok", children: "OK" }),
              /* @__PURE__ */ jsx5(SelectItem, { value: "error", children: "Error" })
            ] })
          ]
        }
      ),
      /* @__PURE__ */ jsx5(Button2, { variant: "outline", size: "xs", onClick: onRefresh, children: "Refresh" }),
      /* @__PURE__ */ jsx5(
        Button2,
        {
          variant: "ghost",
          size: "xs",
          disabled: isClearing || requests.length === 0,
          onClick: onClearSession,
          children: "Clear"
        }
      )
    ] }),
    /* @__PURE__ */ jsx5(ScrollArea2, { className: "flex-1", children: /* @__PURE__ */ jsxs5("div", { className: "flex flex-col gap-1 p-2", children: [
      isLoading && Array.from({ length: 8 }).map((_, idx) => /* @__PURE__ */ jsx5(Skeleton2, { className: "h-12 w-full rounded-md" }, idx)),
      !isLoading && requests.length === 0 && /* @__PURE__ */ jsx5("div", { className: "px-3 py-8 text-center text-xs text-(--ui-text-tertiary)", children: "No requests match the current filter." }),
      requests.map((req) => {
        const active = selectedId === req.id;
        const isError = req.status === "error";
        return /* @__PURE__ */ jsxs5(
          RowButton,
          {
            onClick: () => onSelect(req.id),
            className: cn2(
              "flex w-full flex-col gap-1 rounded-md border border-(--ui-stroke-secondary) px-2.5 py-2 text-left transition-colors",
              "hover:bg-(--chrome-action-hover)",
              isError && "border-destructive/40 bg-destructive/5",
              active && "bg-(--ui-bg-quaternary) ring-1 ring-(--ui-accent)"
            ),
            children: [
              /* @__PURE__ */ jsxs5("div", { className: "flex items-center justify-between gap-2", children: [
                /* @__PURE__ */ jsxs5("div", { className: "flex min-w-0 items-center gap-1.5", children: [
                  /* @__PURE__ */ jsx5(StatusDot2, { tone: isError ? "bad" : "good" }),
                  /* @__PURE__ */ jsxs5("span", { className: "font-mono text-[0.6875rem] tabular-nums text-(--ui-text-tertiary)", children: [
                    "#",
                    req.id,
                    " ",
                    formatTimeClock(req.started_at ?? req.recorded_at)
                  ] }),
                  /* @__PURE__ */ jsx5("span", { className: "truncate text-xs font-medium text-(--ui-text-primary)", children: req.response_model ?? req.model ?? "unknown" })
                ] }),
                /* @__PURE__ */ jsxs5("div", { className: "flex shrink-0 items-center gap-1", children: [
                  req.is_auxiliary === 1 && /* @__PURE__ */ jsx5(Badge4, { variant: "warn", size: "xs", children: req.aux_task ?? "aux" }),
                  isError && /* @__PURE__ */ jsx5(Badge4, { variant: "destructive", size: "xs", children: req.status_code ?? "err" })
                ] })
              ] }),
              /* @__PURE__ */ jsxs5("div", { className: "flex items-center justify-between text-[0.6875rem] tabular-nums text-(--ui-text-tertiary)", children: [
                /* @__PURE__ */ jsxs5("span", { children: [
                  "\u2B06",
                  formatTokens(req.input_tokens),
                  " \u2B07",
                  formatTokens(req.output_tokens),
                  req.finish_reason ? ` \xB7 ${req.finish_reason}` : ""
                ] }),
                /* @__PURE__ */ jsx5("span", { children: formatDuration(req.duration_ms) })
              ] })
            ]
          },
          req.id
        );
      }),
      hasMore && /* @__PURE__ */ jsx5(
        Button2,
        {
          variant: "outline",
          size: "sm",
          className: "mt-1 w-full",
          disabled: isLoadingMore,
          onClick: onLoadMore,
          children: isLoadingMore ? "Loading..." : "Load older requests"
        }
      )
    ] }) })
  ] });
}

// components/SessionList.tsx
import { Badge as Badge5, RowButton as RowButton2, ScrollArea as ScrollArea3, Skeleton as Skeleton3, StatusDot as StatusDot3, cn as cn3, relativeTime } from "@hermes/plugin-sdk";
import { jsx as jsx6, jsxs as jsxs6 } from "react/jsx-runtime";
function SessionList({ sessions, selectedId, isLoading, onSelect }) {
  return /* @__PURE__ */ jsxs6("div", { className: "flex h-full flex-col border-r border-(--ui-stroke-secondary)", children: [
    /* @__PURE__ */ jsxs6("div", { className: "flex items-center justify-between border-b border-(--ui-stroke-secondary) px-3 py-2", children: [
      /* @__PURE__ */ jsx6("span", { className: "text-xs font-semibold tracking-wide text-(--ui-text-secondary) uppercase", children: "Sessions" }),
      /* @__PURE__ */ jsx6(Badge5, { variant: "muted", size: "xs", children: sessions.length })
    ] }),
    /* @__PURE__ */ jsx6(ScrollArea3, { className: "flex-1", children: /* @__PURE__ */ jsxs6("div", { className: "flex flex-col gap-1 p-2", children: [
      isLoading && Array.from({ length: 6 }).map((_, idx) => /* @__PURE__ */ jsx6(Skeleton3, { className: "h-14 w-full rounded-md" }, idx)),
      !isLoading && sessions.length === 0 && /* @__PURE__ */ jsx6("div", { className: "px-2 py-6 text-center text-xs text-(--ui-text-tertiary)", children: "No captured sessions yet. Send a message in Hermes to record requests." }),
      sessions.map((session) => {
        const active = selectedId === session.session_id;
        const label = session.session_id ? session.session_id.slice(0, 14) : "(no session)";
        return /* @__PURE__ */ jsxs6(
          RowButton2,
          {
            onClick: () => onSelect(session.session_id),
            className: cn3(
              "flex w-full flex-col gap-1 rounded-md border border-(--ui-stroke-secondary) px-2.5 py-2 text-left transition-colors",
              "hover:bg-(--chrome-action-hover)",
              active && "bg-(--ui-bg-quaternary) ring-1 ring-(--ui-accent)"
            ),
            children: [
              /* @__PURE__ */ jsxs6("div", { className: "flex items-center justify-between gap-1.5", children: [
                /* @__PURE__ */ jsxs6("div", { className: "flex min-w-0 items-center gap-1.5", children: [
                  /* @__PURE__ */ jsx6(StatusDot3, { tone: session.error_count > 0 ? "bad" : "good" }),
                  /* @__PURE__ */ jsx6("span", { className: "truncate font-mono text-xs font-medium text-(--ui-text-primary)", children: label })
                ] }),
                session.platform && /* @__PURE__ */ jsx6(Badge5, { variant: "outline", size: "xs", children: session.platform })
              ] }),
              session.models.length > 0 && /* @__PURE__ */ jsxs6("div", { className: "flex flex-wrap gap-1", children: [
                session.models.slice(0, 2).map((model) => /* @__PURE__ */ jsx6(Badge5, { variant: "muted", size: "xs", className: "max-w-36 truncate", children: model }, model)),
                session.models.length > 2 && /* @__PURE__ */ jsxs6(Badge5, { variant: "muted", size: "xs", children: [
                  "+",
                  session.models.length - 2
                ] })
              ] }),
              /* @__PURE__ */ jsxs6("div", { className: "flex items-center justify-between text-[0.6875rem] tabular-nums text-(--ui-text-tertiary)", children: [
                /* @__PURE__ */ jsxs6("span", { children: [
                  session.request_count,
                  " req",
                  session.error_count > 0 ? ` \xB7 ${session.error_count} err` : ""
                ] }),
                /* @__PURE__ */ jsxs6("span", { children: [
                  "\u2B06",
                  formatTokens(session.input_tokens),
                  " \u2B07",
                  formatTokens(session.output_tokens),
                  " \xB7",
                  " ",
                  session.last_at ? relativeTime(session.last_at * 1e3) : "\u2014"
                ] })
              ] })
            ]
          },
          session.session_id
        );
      })
    ] }) })
  ] });
}

// components/InspectorPage.tsx
import { jsx as jsx7, jsxs as jsxs7 } from "react/jsx-runtime";
function InspectorPage() {
  const queryClient = useQueryClient2();
  const { data: health, isLoading: healthLoading } = useHealth();
  const [selectedSessionId, setSelectedSessionId] = useState3(() => {
    try {
      return getContext().storage.get("lastSessionId", null);
    } catch {
      return null;
    }
  });
  const [selectedRequestId, setSelectedRequestId] = useState3(null);
  const [detailTab, setDetailTab] = useState3(() => {
    try {
      const saved = getContext().storage.get("lastDetailTab", "chat");
      return saved === "raw" || saved === "usage" ? saved : "chat";
    } catch {
      return "chat";
    }
  });
  const [statusFilter, setStatusFilter] = useState3("all");
  const [searchQuery, setSearchQuery] = useState3("");
  const [extraRequests, setExtraRequests] = useState3([]);
  const [extraHasMore, setExtraHasMore] = useState3(null);
  const [loadingMore, setLoadingMore] = useState3(false);
  const backendReady = Boolean(health?.ok);
  const sessionsQuery = useSessions(backendReady);
  const sessions = sessionsQuery.data?.sessions ?? [];
  useEffect(() => {
    if (!selectedSessionId && sessions.length > 0) {
      setSelectedSessionId(sessions[0].session_id);
    }
  }, [selectedSessionId, sessions]);
  const filters = useMemo(
    () => ({
      status: statusFilter === "all" ? void 0 : statusFilter,
      q: searchQuery.trim() || void 0,
      limit: 100
    }),
    [statusFilter, searchQuery]
  );
  useEffect(() => {
    setExtraRequests([]);
    setExtraHasMore(null);
  }, [selectedSessionId, statusFilter, searchQuery]);
  const requestsQuery = useRequests(selectedSessionId, filters, backendReady);
  const clearMutation = useClearData();
  const mergedRequests = useMemo(() => {
    const head = requestsQuery.data?.requests ?? [];
    if (extraRequests.length === 0) return head;
    const seen = new Set(head.map((r) => r.id));
    return [...head, ...extraRequests.filter((r) => !seen.has(r.id))];
  }, [requestsQuery.data?.requests, extraRequests]);
  const hasMore = extraHasMore ?? Boolean(requestsQuery.data?.has_more);
  if (healthLoading) {
    return /* @__PURE__ */ jsx7("div", { className: "flex h-full items-center justify-center", children: /* @__PURE__ */ jsx7(GlyphSpinner, {}) });
  }
  if (!backendReady) {
    return /* @__PURE__ */ jsx7("div", { className: "flex h-full items-center justify-center p-6", children: /* @__PURE__ */ jsx7(
      EmptyState3,
      {
        title: "LLM Interceptor backend not enabled",
        description: "Run 'hermes plugins enable llm-interceptor' and restart the Hermes backend to start capturing requests."
      }
    ) });
  }
  const handleSelectSession = (sessionId) => {
    setSelectedSessionId(sessionId);
    setSelectedRequestId(null);
    try {
      getContext().storage.set("lastSessionId", sessionId);
    } catch {
    }
  };
  const handleLoadMore = async () => {
    if (!selectedSessionId || mergedRequests.length === 0 || loadingMore) return;
    const oldest = mergedRequests[mergedRequests.length - 1];
    setLoadingMore(true);
    try {
      const page = await fetchRequests(selectedSessionId, { ...filters, beforeId: oldest.id });
      setExtraRequests((prev) => [...prev, ...page.requests]);
      setExtraHasMore(page.has_more);
    } catch (err) {
      host.notifyError(err, "Failed to load older requests");
    } finally {
      setLoadingMore(false);
    }
  };
  const handleClearSession = () => {
    if (!selectedSessionId) return;
    clearMutation.mutate(selectedSessionId, {
      onSuccess: () => {
        setSelectedRequestId(null);
        setExtraRequests([]);
        setExtraHasMore(null);
      },
      onError: (err) => host.notifyError(err, "Failed to clear session logs")
    });
  };
  return /* @__PURE__ */ jsxs7("div", { className: "grid h-full min-h-0 grid-cols-[280px_minmax(320px,1fr)_minmax(400px,1.4fr)] overflow-hidden", children: [
    /* @__PURE__ */ jsx7(
      SessionList,
      {
        sessions,
        selectedId: selectedSessionId,
        isLoading: sessionsQuery.isLoading,
        onSelect: handleSelectSession
      }
    ),
    /* @__PURE__ */ jsx7(
      RequestList,
      {
        sessionId: selectedSessionId,
        requests: mergedRequests,
        hasMore,
        isLoading: requestsQuery.isLoading,
        isLoadingMore: loadingMore,
        selectedId: selectedRequestId,
        statusFilter,
        searchQuery,
        onStatusChange: setStatusFilter,
        onSearchChange: setSearchQuery,
        onSelect: setSelectedRequestId,
        onRefresh: () => invalidateInspectorQueries(queryClient),
        onLoadMore: () => void handleLoadMore(),
        onClearSession: handleClearSession,
        isClearing: clearMutation.isPending
      }
    ),
    /* @__PURE__ */ jsx7(RequestDetail, { requestId: selectedRequestId, tab: detailTab, onTabChange: setDetailTab })
  ] });
}

// components/StatusChip.tsx
import { Tip, cn as cn4, host as host2, useQueryClient as useQueryClient3 } from "@hermes/plugin-sdk";
import { useEffect as useEffect2 } from "react";
import { jsx as jsx8, jsxs as jsxs8 } from "react/jsx-runtime";
function StatusChip({
  subscribe
}) {
  const queryClient = useQueryClient3();
  const { data: health } = useHealth();
  const enabled = Boolean(health?.ok && health?.statusbar_chip !== false);
  const { data: stats } = useStats("24h", enabled);
  useEffect2(() => {
    if (!subscribe) return;
    return subscribe(() => invalidateInspectorQueries(queryClient));
  }, [queryClient, subscribe]);
  if (!enabled || !stats) {
    return null;
  }
  const inp = formatTokens(stats.totals.input_tokens);
  const out = formatTokens(stats.totals.output_tokens);
  return /* @__PURE__ */ jsx8(Tip, { label: `LLM Interceptor (24h): ${stats.totals.requests} requests, ${stats.totals.errors} errors`, children: /* @__PURE__ */ jsx8(
    "button",
    {
      type: "button",
      onClick: () => host2.navigate("/llm-interceptor"),
      className: cn4(
        "inline-flex h-full items-center gap-1 rounded-none px-1.5 text-[0.6875rem] tabular-nums transition-colors",
        "text-(--ui-text-tertiary) hover:bg-(--chrome-action-hover) hover:text-(--ui-text-primary)"
      ),
      children: /* @__PURE__ */ jsxs8("span", { children: [
        "\u2B06",
        inp,
        " \u2B07",
        out
      ] })
    }
  ) });
}

// index.tsx
import { Fragment, jsx as jsx9, jsxs as jsxs9 } from "react/jsx-runtime";
function EventBridge({ onSubscribe }) {
  const queryClient = useQueryClient4();
  useEffect3(() => {
    return onSubscribe(() => invalidateInspectorQueries(queryClient));
  }, [queryClient, onSubscribe]);
  return null;
}
function InspectorRoot({
  subscribe
}) {
  return /* @__PURE__ */ jsxs9(Fragment, { children: [
    /* @__PURE__ */ jsx9(EventBridge, { onSubscribe: subscribe }),
    /* @__PURE__ */ jsx9(InspectorPage, {})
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
        render: () => /* @__PURE__ */ jsx9(InspectorRoot, { subscribe })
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
        render: () => /* @__PURE__ */ jsx9(StatusChip, { subscribe })
      },
      {
        id: "open",
        area: PALETTE_AREA,
        data: {
          id: "llm-interceptor.open",
          label: "Open LLM Interceptor",
          keywords: ["llm", "interceptor", "inspector", "requests", "prompts", "tokens"],
          run: () => host3.navigate("/llm-interceptor")
        }
      }
    ]);
  }
};
var index_default = plugin;
export {
  index_default as default
};
