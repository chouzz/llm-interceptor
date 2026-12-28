
// --- API Types (from Backend) ---

export interface SessionSummary {
  id: string;
  timestamp: string;
  request_count: number;
  total_latency_ms: number;
  total_tokens: number;
  duration_ms: number;
  failed_count: number;
  agent?: string | null;
  external_session_id?: string | null;
  status?: 'active' | 'closed' | string | null;
  capture_mode?: 'auto' | 'manual' | string | null;
  session_note?: string;
}

export interface AnnotationData {
  session_note: string;
  requests: Record<string, string>; // key: sequenceId (e.g., "001"), value: note
}

declare global {
  const __BUILD_COMMIT__: string;
}

export interface WatchStatus {
  output_dir: string;
  is_default_output_dir?: boolean;
  has_sessions: boolean;
  active: boolean;
  session_id: string | null;
  mode?: 'auto' | 'manual' | string;
  active_sessions?: string[];
  version?: string;
  commit?: string | null;
}

export interface LogRecord {
  type: "request" | "response";
  request_id: string;
  timestamp: string;
  status_code?: number;
  method?: string;
  url?: string;
  body: unknown;
  latency_ms?: number;
  headers?: Record<string, string>;
}

export interface RequestResponsePair {
  request: LogRecord | null;
  response: LogRecord | null;
}

export interface UsageMetrics {
  input_tokens: number;
  output_tokens: number;
  total_tokens: number;
  cache_read_tokens?: number | null;
  cache_write_tokens?: number | null;
}

export interface ResponseToolCall {
  name: string;
  id?: string | null;
  args_preview?: string;
  args_truncated?: boolean;
}

export interface ExchangeSummary {
  id: string;
  sequence_id: string;
  timestamp: string;
  request_method: string;
  request_url: string;
  status_code: number;
  latency_ms: number;
  provider?: string;
  model: string;
  system_prompt_key: string;
  usage?: UsageMetrics;
  has_response: boolean;
  tool_names: string[];
  response_tool_calls?: ResponseToolCall[];
}

export interface SessionOverview {
  id: string;
  exchanges: ExchangeSummary[];
}

export interface ExchangeDetail {
  id: string;
  sequence_id: string;
  provider?: string;
  model?: string;
  system_prompt_key?: string;
  usage?: UsageMetrics | null;
  tool_names?: string[];
  response_tool_calls?: ResponseToolCall[];
  pair: RequestResponsePair;
}


// --- UI Internal Types (Normalized) ---

// Raw JSON File Structures (Mapped from LogRecord)
export interface RawRequest {
  type: 'request';
  id: string;
  timestamp: string;
  method: string;
  url: string;
  headers: Record<string, string>;
  body: unknown;
}

export interface RawResponse {
  type: 'response';
  request_id?: string;
  timestamp: string;
  status_code: number;
  latency_ms: number;
  body: unknown;
}

export interface NormalizedMessage {
  role: 'user' | 'assistant' | 'system';
  content: unknown; // Provider payloads vary; UI components will narrow as needed
}

export interface NormalizedTool {
  name: string;
  description?: string;
  input_schema?: unknown; // JSON Schema
}

export interface NormalizedExchange {
  id: string;
  sequenceId?: string; // e.g. "001"
  timestamp: string;
  latencyMs: number;
  statusCode: number;
  provider?: string;
  model: string;
  systemPromptKey: string;
  toolNames: string[];
  responseToolCalls: ResponseToolCall[];
  hasFullDetails: boolean;

  // Grouped Data
  systemPrompt?: unknown; // Extracted system prompt; can be text or provider content blocks
  messages: NormalizedMessage[]; // The conversation context sent TO the model
  tools?: NormalizedTool[]; // Tools defined in the request

  responseContent: unknown; // The answer FROM the model (provider-dependent)
  usage?: UsageMetrics;

  // Original raw data for debugging
  rawRequest: RawRequest;
  rawResponse: RawResponse | null;
}

export interface Session {
  id: string;
  name: string; // usually the folder name
  exchanges: NormalizedExchange[];
}
