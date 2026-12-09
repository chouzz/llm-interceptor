import type {
  ExchangeDetail,
  NormalizedExchange,
  NormalizedMessage,
  NormalizedTool,
  RawRequest,
  RawResponse,
  Session,
  SessionOverview,
  RequestResponsePair,
} from './types';

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value);

const asString = (value: unknown, fallback = ''): string =>
  typeof value === 'string' ? value : fallback;

/**
 * Detects if the request body follows OpenAI structure.
 */
const isOpenAIFormat = (body: unknown): boolean => {
  if (!isRecord(body)) return false;

  // Check for OpenAI specific tool format
  const tools = body.tools;
  if (
    Array.isArray(tools) &&
    tools.some((t) => isRecord(t) && t.type === 'function')
  ) {
    return true;
  }

  // Check for OpenAI specific message roles or properties
  const messages = body.messages;
  if (
    Array.isArray(messages) &&
    messages.some(
      (m) =>
        isRecord(m) &&
        (m.role === 'tool' || m.role === 'developer' || 'tool_calls' in m)
    )
  ) {
    return true;
  }

  // If system is strictly in messages and not at top level (Anthropic uses top level system usually)
  if (!('system' in body) && Array.isArray(messages) && messages.some((m) => isRecord(m) && m.role === 'system')) {
    return true;
  }

  return false;
};

const RESPONSES_URL_RE = /\/responses(?:\/|\?|#|$)/;

/**
 * Detects if the request body follows the OpenAI Responses API structure
 * (prompt carried in `input` instead of `messages`).
 *
 * When the request URL is available it takes priority: embeddings requests
 * also carry a top-level `input` without `messages` and must not be treated
 * as Responses chat payloads. Without a URL, fall back to body heuristics
 * that require Responses-specific fields beyond a bare `input`.
 */
const isOpenAIResponsesFormat = (body: unknown, url?: string): boolean => {
  if (typeof url === 'string' && url) {
    return RESPONSES_URL_RE.test(url);
  }
  if (!isRecord(body)) return false;
  if (!('input' in body) || 'messages' in body) return false;
  if (typeof body.input !== 'string' && !Array.isArray(body.input)) return false;
  return (
    typeof body.instructions === 'string' ||
    'previous_response_id' in body ||
    'max_output_tokens' in body
  );
};

const GEMINI_OPENAI_COMPAT_RE = /\/openai(?:\/|\?|#|$)/i;
const GEMINI_URL_ACTION_RE = /:(?:streamGenerateContent|generateContent|countTokens)(?:\?|#|$)/i;
const GEMINI_MODEL_PATH_RE = /\/models\/([^/:?#]+)/;

const GEMINI_REQUEST_KEYS = [
  'contents',
  'systemInstruction',
  'system_instruction',
  'tools',
  'generationConfig',
  'generation_config',
] as const;

const GEMINI_RESPONSE_KEYS = [
  'candidates',
  'usageMetadata',
  'usage_metadata',
  'promptFeedback',
  'prompt_feedback',
  'modelVersion',
  'model_version',
] as const;

const GEMINI_BUILTIN_TOOL_KEYS = [
  'googleSearch',
  'google_search',
  'googleSearchRetrieval',
  'google_search_retrieval',
  'codeExecution',
  'code_execution',
  'urlContext',
  'url_context',
  'googleMaps',
  'google_maps',
  'computerUse',
  'computer_use',
  'fileSearch',
  'file_search',
] as const;

const unwrapGeminiRequest = (body: unknown): Record<string, unknown> | null => {
  if (!isRecord(body)) return null;
  if (
    isRecord(body.request) &&
    GEMINI_REQUEST_KEYS.some((key) => key in (body.request as Record<string, unknown>))
  ) {
    return body.request;
  }
  return body;
};

const unwrapGeminiResponse = (body: unknown): Record<string, unknown> | null => {
  if (!isRecord(body)) return null;
  if (
    isRecord(body.response) &&
    GEMINI_RESPONSE_KEYS.some((key) => key in (body.response as Record<string, unknown>))
  ) {
    return body.response;
  }
  return body;
};

const isGeminiFormat = (body: unknown, url?: string): boolean => {
  if (!isRecord(body)) return false;
  if (typeof url === 'string' && url && GEMINI_OPENAI_COMPAT_RE.test(url)) {
    return false;
  }
  if ('messages' in body) return false;
  if (typeof url === 'string' && url && GEMINI_URL_ACTION_RE.test(url)) {
    return true;
  }
  const inner = unwrapGeminiRequest(body);
  if (!inner) return false;
  if ('contents' in inner || 'systemInstruction' in inner || 'system_instruction' in inner) {
    return true;
  }
  const tools = inner.tools;
  if (
    Array.isArray(tools) &&
    tools.some((t) => isRecord(t) && ('functionDeclarations' in t || 'function_declarations' in t))
  ) {
    return true;
  }
  return false;
};

const cleanModelName = (value: unknown): string | undefined => {
  if (typeof value !== 'string') return undefined;
  const trimmed = value.trim();
  if (!trimmed) return undefined;
  return trimmed.startsWith('models/') ? trimmed.slice('models/'.length) : trimmed;
};

const extractGeminiModel = (reqBody: unknown, url?: string, respBody?: unknown): string => {
  if (isRecord(reqBody)) {
    const reqModel = cleanModelName(reqBody.model);
    if (reqModel) return reqModel;
  }
  if (typeof url === 'string' && url) {
    const match = url.match(GEMINI_MODEL_PATH_RE);
    if (match?.[1]) return match[1];
  }
  const checkResp = (candidate: unknown): string | undefined => {
    const inner = unwrapGeminiResponse(candidate);
    if (!inner) return undefined;
    return (
      cleanModelName(inner.modelVersion) ??
      cleanModelName(inner.model_version) ??
      cleanModelName(inner.model)
    );
  };
  if (Array.isArray(respBody)) {
    for (let i = respBody.length - 1; i >= 0; i -= 1) {
      const m = checkResp(respBody[i]);
      if (m) return m;
    }
  } else {
    const m = checkResp(respBody);
    if (m) return m;
  }
  return 'unknown-model';
};

const extractUsagePayload = (respBody: unknown): unknown => {
  if (Array.isArray(respBody)) {
    for (let i = respBody.length - 1; i >= 0; i -= 1) {
      const found = extractUsagePayload(respBody[i]);
      if (found !== undefined) return found;
    }
    return undefined;
  }
  const inner = unwrapGeminiResponse(respBody);
  if (!inner) return undefined;
  if ('usage' in inner && inner.usage !== undefined) return inner.usage;
  if ('usageMetadata' in inner && inner.usageMetadata !== undefined) return inner.usageMetadata;
  if ('usage_metadata' in inner && inner.usage_metadata !== undefined) return inner.usage_metadata;
  return undefined;
};

/**
 * Normalizes provider-specific token usage stats into {input_tokens, output_tokens}.
 */
const normalizeUsageMetrics = (rawUsage: unknown) => {
  if (!isRecord(rawUsage)) return undefined;

  const safeNumber = (value: unknown): number | undefined =>
    typeof value === 'number' && Number.isFinite(value) ? value : undefined;

  const inputRaw =
    rawUsage.input_tokens ??
    rawUsage.prompt_tokens ??
    rawUsage.promptTokenCount ??
    rawUsage.prompt_token_count;
  let outputRaw = rawUsage.output_tokens ?? rawUsage.completion_tokens;
  if (outputRaw === undefined) {
    const cand = safeNumber(rawUsage.candidatesTokenCount ?? rawUsage.candidates_token_count);
    const thoughts = safeNumber(rawUsage.thoughtsTokenCount ?? rawUsage.thoughts_token_count);
    if (cand !== undefined || thoughts !== undefined) {
      outputRaw = (cand ?? 0) + (thoughts ?? 0);
    }
  }
  const totalRaw =
    rawUsage.total_tokens ?? rawUsage.totalTokenCount ?? rawUsage.total_token_count;

  let input = safeNumber(inputRaw);
  let output = safeNumber(outputRaw);
  const total = safeNumber(totalRaw);

  if (input === undefined && output === undefined && total === undefined) {
    return undefined;
  }

  if (input === undefined && total !== undefined && output !== undefined) {
    input = Math.max(total - output, 0);
  }

  if (output === undefined && total !== undefined && input !== undefined) {
    output = Math.max(total - input, 0);
  }

  const inputFinal = input ?? total ?? 0;
  const outputFinal = output ?? 0;
  // Anthropic omits total_tokens and excludes cache tokens from input_tokens.
  const anthropicCacheRead = safeNumber(rawUsage.cache_read_input_tokens) ?? 0;
  const anthropicCacheWrite = safeNumber(rawUsage.cache_creation_input_tokens) ?? 0;
  const totalFinal =
    total ?? (inputFinal + outputFinal + anthropicCacheRead + anthropicCacheWrite);

  return {
    input_tokens: inputFinal,
    output_tokens: outputFinal,
    total_tokens: totalFinal,
  };
};

/**
 * Convert OpenAI system content (string/array/object) to readable string.
 */
const extractProviderTextContent = (content: unknown): string => {
  if (typeof content === 'string') return content;
  if (Array.isArray(content)) {
    return content
      .map((block) => {
        if (typeof block === 'string') return block;
        if (isRecord(block)) {
          if (typeof block.text === 'string') return block.text;
          return JSON.stringify(block, null, 2);
        }
        return String(block);
      })
      .join('\n');
  }
  if (isRecord(content)) return JSON.stringify(content, null, 2);
  if (content === undefined || content === null) return '';
  return String(content);
};

/**
 * Normalizes an OpenAI-style request body into our standard format.
 */
const normalizeOpenAIRequest = (
  body: unknown
): { system: string | undefined; messages: NormalizedMessage[]; tools: NormalizedTool[]; model: string } => {
  const model = isRecord(body) ? asString(body.model, 'unknown-model') : 'unknown-model';

  const rawMessages = isRecord(body) && Array.isArray(body.messages) ? body.messages : [];

  // 1. Extract System Prompt (OpenAI puts it in messages)
  const systemMessages = rawMessages.filter(
    (m) => isRecord(m) && (m.role === 'system' || m.role === 'developer')
  );
  const system =
    systemMessages.length > 0
      ? systemMessages
          .map((m) => (isRecord(m) ? extractProviderTextContent(m.content) : ''))
          .filter(Boolean)
          .join('\n')
      : undefined;

  // 2. Normalize Tools
  const toolsSrc = isRecord(body) && Array.isArray(body.tools) ? body.tools : [];
  const tools: NormalizedTool[] = toolsSrc
    .map((t) => {
      if (!isRecord(t)) return null;
      // OpenAI Tool format: { type: 'function', function: { name, description, parameters } }
      if (t.type === 'function' && isRecord(t.function)) {
        const fn = t.function;
        const tool: NormalizedTool = {
          name: asString(fn.name, 'unknown'),
          input_schema: fn.parameters,
        };
        if (typeof fn.description === 'string') {
          tool.description = fn.description;
        }
        return tool;
      }
      return null;
    })
    .filter((t): t is NormalizedTool => t !== null);

  // 3. Normalize Messages (Convert OpenAI structure to "Normalized" Anthropic-like structure for UI)
  const messages: NormalizedMessage[] = rawMessages
    .filter((m) => !(isRecord(m) && (m.role === 'system' || m.role === 'developer')))
    .map((m) => {
      const role = isRecord(m) ? asString(m.role, 'user') : 'user';

      // Handle Assistant with Tool Calls
      if (role === 'assistant' && isRecord(m) && Array.isArray(m.tool_calls)) {
        const contentBlocks: Record<string, unknown>[] = [];
        if (m.content) {
          contentBlocks.push({ type: 'text', text: m.content });
        }
        m.tool_calls.forEach((tc) => {
          if (!isRecord(tc)) return;
          const fn = isRecord(tc.function) ? tc.function : null;
          const argsRaw = fn ? asString(fn.arguments, '{}') : '{}';

          let input: unknown = {};
          try {
            input = JSON.parse(argsRaw);
          } catch {
            input = { error: 'Failed to parse arguments', raw: argsRaw };
          }

          contentBlocks.push({
            type: 'tool_use',
            name: fn ? asString(fn.name, 'unknown') : 'unknown',
            input,
            id: tc.id,
          });
        });
        return { role: 'assistant', content: contentBlocks };
      }

      // Handle Tool Results (OpenAI 'tool' role -> Normalized 'user' role with tool_result block)
      if (role === 'tool' && isRecord(m)) {
        return {
          role: 'user',
          content: [
            {
              type: 'tool_result',
              tool_use_id: m.tool_call_id,
              content: m.content,
            },
          ],
        };
      }

      // Standard User/Assistant Text
      return {
        role: role as NormalizedMessage['role'],
        content: isRecord(m) ? m.content : m,
      };
    });

  return { system, messages, tools, model };
};

/**
 * Converts a Responses API function_call item into a normalized tool_use block.
 */
const normalizeResponsesFunctionCall = (item: Record<string, unknown>): Record<string, unknown> => {
  const argsRaw = asString(item.arguments, '');
  let input: unknown = {};
  if (argsRaw) {
    try {
      input = JSON.parse(argsRaw);
    } catch {
      input = { error: 'Failed to parse arguments', raw: argsRaw };
    }
  }
  return {
    type: 'tool_use',
    name: asString(item.name, 'unknown'),
    input,
    id: item.call_id !== undefined ? item.call_id : item.id,
  };
};

/**
 * Converts Responses API message content parts into UI content blocks.
 */
const normalizeResponsesContentParts = (content: unknown): unknown => {
  if (typeof content === 'string') return content;
  if (!Array.isArray(content)) return content;
  return content
    .map((part) => {
      if (typeof part === 'string') return { type: 'text', text: part };
      if (!isRecord(part)) return null;
      if (
        (part.type === 'input_text' || part.type === 'output_text' || part.type === 'summary_text') &&
        typeof part.text === 'string'
      ) {
        return { type: 'text', text: part.text };
      }
      if (typeof part.text === 'string') {
        return { type: 'text', text: part.text };
      }
      return part;
    })
    .filter((part) => part !== null);
};

/**
 * Normalizes an OpenAI Responses API request body into our standard format.
 */
const normalizeOpenAIResponsesRequest = (
  body: unknown
): { system: string | undefined; messages: NormalizedMessage[]; tools: NormalizedTool[]; model: string } => {
  const model = isRecord(body) ? asString(body.model, 'unknown-model') : 'unknown-model';

  // The Responses API carries the system prompt in `instructions`
  const instructions = isRecord(body) ? body.instructions : undefined;
  const system =
    typeof instructions === 'string' && instructions.trim() ? instructions : undefined;

  // Responses API tools are flat: { type: 'function', name, parameters, description }
  const toolsSrc = isRecord(body) && Array.isArray(body.tools) ? body.tools : [];
  const tools: NormalizedTool[] = toolsSrc
    .map((t) => {
      if (!isRecord(t)) return null;
      if (t.type === 'function' && typeof t.name === 'string') {
        const tool: NormalizedTool = {
          name: t.name,
          input_schema: t.parameters,
        };
        if (typeof t.description === 'string') {
          tool.description = t.description;
        }
        return tool;
      }
      return null;
    })
    .filter((t): t is NormalizedTool => t !== null);

  // Input is a string shorthand or a list of typed items
  const input = isRecord(body) ? body.input : undefined;
  let messages: NormalizedMessage[] = [];
  if (typeof input === 'string') {
    messages = [{ role: 'user', content: input }];
  } else if (Array.isArray(input)) {
    messages = input
      .filter((item): item is Record<string, unknown> => isRecord(item))
      .filter((item) => item.type !== 'reasoning')
      .map((item) => {
        const itemType = asString(item.type, '');

        // Prior assistant tool call
        if (itemType === 'function_call') {
          return {
            role: 'assistant' as const,
            content: [normalizeResponsesFunctionCall(item)],
          };
        }

        // Tool result
        if (itemType === 'function_call_output') {
          let output: unknown = item.output;
          if (typeof output === 'string') {
            try {
              output = JSON.parse(output);
            } catch {
              // keep raw string
            }
          }
          return {
            role: 'user' as const,
            content: [
              {
                type: 'tool_result',
                tool_use_id: item.call_id,
                content: output,
              },
            ],
          };
        }

        return {
          role: asString(item.role, 'user') as NormalizedMessage['role'],
          content: normalizeResponsesContentParts(item.content),
        };
      });
  }

  return { system, messages, tools, model };
};

const formatInlineDataSize = (base64Data: unknown): string => {
  if (typeof base64Data !== 'string' || !base64Data) return 'empty';
  const approxBytes = Math.floor((base64Data.length * 3) / 4);
  if (approxBytes >= 1024) {
    return `${(approxBytes / 1024).toFixed(1)} KB base64`;
  }
  return `${approxBytes} B base64`;
};

const normalizeGeminiParts = (parts: unknown): Record<string, unknown>[] => {
  if (!Array.isArray(parts)) return [];
  const blocks: Record<string, unknown>[] = [];

  parts.forEach((part) => {
    if (!isRecord(part)) {
      if (typeof part === 'string' && part) {
        blocks.push({ type: 'text', text: part });
      }
      return;
    }

    if (part.thought === true && typeof part.text === 'string') {
      if (part.text) {
        blocks.push({ type: 'thinking', thinking: part.text });
      }
      return;
    }

    const fc = isRecord(part.functionCall)
      ? part.functionCall
      : isRecord(part.function_call)
        ? part.function_call
        : null;
    if (fc) {
      let input: unknown = {};
      if (typeof fc.args === 'string') {
        try {
          input = JSON.parse(fc.args);
        } catch {
          input = { error: 'Failed to parse arguments', raw: fc.args };
        }
      } else if (fc.args !== undefined) {
        input = fc.args;
      }
      const name = asString(fc.name, 'unknown');
      blocks.push({
        type: 'tool_use',
        id: fc.id ?? name,
        name,
        input,
      });
      return;
    }

    const fr = isRecord(part.functionResponse)
      ? part.functionResponse
      : isRecord(part.function_response)
        ? part.function_response
        : null;
    if (fr) {
      const toolUseId = asString(fr.id) || asString(fr.name) || 'unknown';
      blocks.push({
        type: 'tool_result',
        tool_use_id: toolUseId,
        content: fr.response !== undefined ? fr.response : fr,
      });
      return;
    }

    const execCode = isRecord(part.executableCode)
      ? part.executableCode
      : isRecord(part.executable_code)
        ? part.executable_code
        : null;
    if (execCode) {
      const lang = asString(execCode.language, '').toLowerCase();
      const code = asString(execCode.code, '');
      blocks.push({ type: 'text', text: `\`\`\`${lang}\n${code}\n\`\`\`` });
      return;
    }

    const execResult = isRecord(part.codeExecutionResult)
      ? part.codeExecutionResult
      : isRecord(part.code_execution_result)
        ? part.code_execution_result
        : null;
    if (execResult) {
      const outcome = asString(execResult.outcome, 'RESULT');
      const output = asString(execResult.output, '');
      blocks.push({ type: 'text', text: `[Code Execution (${outcome})]\n${output}` });
      return;
    }

    const inlineData = isRecord(part.inlineData)
      ? part.inlineData
      : isRecord(part.inline_data)
        ? part.inline_data
        : null;
    if (inlineData) {
      const mimeType = asString(
        inlineData.mimeType ?? inlineData.mime_type,
        'application/octet-stream'
      );
      const sizeInfo = formatInlineDataSize(inlineData.data);
      blocks.push({ type: 'text', text: `[inlineData: ${mimeType} (${sizeInfo})]` });
      return;
    }

    const fileData = isRecord(part.fileData)
      ? part.fileData
      : isRecord(part.file_data)
        ? part.file_data
        : null;
    if (fileData) {
      const mimeType = asString(fileData.mimeType ?? fileData.mime_type, 'unknown');
      const fileUri = asString(fileData.fileUri ?? fileData.file_uri, '');
      blocks.push({ type: 'text', text: `[fileData: ${mimeType} — ${fileUri}]` });
      return;
    }

    if (typeof part.text === 'string') {
      if (part.text) {
        blocks.push({ type: 'text', text: part.text });
      }
      return;
    }

    if ('thoughtSignature' in part || 'thought_signature' in part) {
      return;
    }

    blocks.push({ type: 'text', text: JSON.stringify(part, null, 2) });
  });

  return blocks;
};

const extractGeminiResponseBlocks = (respBody: unknown): Record<string, unknown>[] => {
  if (Array.isArray(respBody)) {
    const allBlocks: Record<string, unknown>[] = [];
    respBody.forEach((chunk) => {
      allBlocks.push(...extractGeminiResponseBlocks(chunk));
    });
    return allBlocks;
  }
  const inner = unwrapGeminiResponse(respBody);
  if (!inner || !Array.isArray(inner.candidates)) return [];
  const blocks: Record<string, unknown>[] = [];
  inner.candidates.forEach((cand) => {
    if (!isRecord(cand) || !isRecord(cand.content)) return;
    blocks.push(...normalizeGeminiParts(cand.content.parts));
  });
  return blocks;
};

/**
 * Normalizes a Google Gemini API request body (direct or Cloud Code Assist envelope).
 */
const normalizeGeminiRequest = (
  body: unknown,
  url?: string,
  respBody?: unknown
): { system: string | undefined; messages: NormalizedMessage[]; tools: NormalizedTool[]; model: string } => {
  const model = extractGeminiModel(body, url, respBody);
  const inner = unwrapGeminiRequest(body);
  if (!inner) {
    return { system: undefined, messages: [], tools: [], model };
  }

  const si = inner.systemInstruction ?? inner.system_instruction;
  let system: string | undefined;
  if (typeof si === 'string') {
    system = si.trim() ? si : undefined;
  } else if (isRecord(si)) {
    const siText = Array.isArray(si.parts)
      ? si.parts
          .map((p) => (isRecord(p) && typeof p.text === 'string' ? p.text : ''))
          .filter(Boolean)
          .join('\n')
      : extractProviderTextContent(si);
    system = siText.trim() ? siText : undefined;
  }

  const toolsSrc = Array.isArray(inner.tools) ? inner.tools : [];
  const tools: NormalizedTool[] = [];
  toolsSrc.forEach((t) => {
    if (!isRecord(t)) return;
    const decls = Array.isArray(t.functionDeclarations)
      ? t.functionDeclarations
      : Array.isArray(t.function_declarations)
        ? t.function_declarations
        : null;
    if (decls) {
      decls.forEach((fn) => {
        if (!isRecord(fn)) return;
        const tool: NormalizedTool = {
          name: asString(fn.name, 'unknown'),
          input_schema: fn.parameters ?? fn.parametersJsonSchema ?? fn.parameters_json_schema,
        };
        if (typeof fn.description === 'string') {
          tool.description = fn.description;
        }
        tools.push(tool);
      });
    }
    GEMINI_BUILTIN_TOOL_KEYS.forEach((key) => {
      if (key in t) {
        tools.push({
          name: key,
          description: 'Built-in Gemini tool',
          input_schema: t[key],
        });
      }
    });
  });

  const contentsSrc = Array.isArray(inner.contents) ? inner.contents : [];
  const messages: NormalizedMessage[] = contentsSrc
    .filter((item): item is Record<string, unknown> => isRecord(item))
    .map((item) => {
      const rawRole = asString(item.role, 'user');
      const role: NormalizedMessage['role'] =
        rawRole === 'model' ? 'assistant' : rawRole === 'system' ? 'system' : 'user';
      return {
        role,
        content: normalizeGeminiParts(item.parts),
      };
    })
    .filter((msg) => !Array.isArray(msg.content) || msg.content.length > 0);

  return { system, messages, tools, model };
};

/**
 * Normalizes an Anthropic-style request body into our standard format.
 */
const normalizeAnthropicRequest = (  body: unknown
): { system: unknown; messages: NormalizedMessage[]; tools: NormalizedTool[]; model: string } => {
  if (!isRecord(body)) return { system: undefined, messages: [], tools: [], model: 'unknown' };

  const model = asString(body.model, 'unknown-model');

  // System prompt can be a string or an array of content blocks in Anthropic.
  // Preserve arrays so the chat/system views can render each block separately.
  const system: unknown =
    typeof body.system === 'string' || Array.isArray(body.system) ? body.system : undefined;

  const messages: NormalizedMessage[] = Array.isArray(body.messages)
    ? body.messages
        .filter((message): message is Record<string, unknown> => isRecord(message))
        .map((message) => ({
          role: asString(message.role, 'user') as NormalizedMessage['role'],
          content: message.content,
        }))
    : [];

  const tools: NormalizedTool[] = Array.isArray(body.tools)
    ? body.tools
        .map((t) => {
          if (!isRecord(t)) return null;
          const tool: NormalizedTool = {
            name: asString(t.name, 'unknown'),
            input_schema: t.input_schema,
          };
          if (typeof t.description === 'string') {
            tool.description = t.description;
          }
          return tool;
        })
        .filter((t): t is NormalizedTool => t !== null)
    : [];

  return { system, messages, tools, model };
};

const normalizeExchangePair = (
  pair: RequestResponsePair,
  index: number,
  fallbackSessionId: string,
  sequenceId?: string
): NormalizedExchange | null => {
  if (!pair.request) return null;

  const rawRequest: RawRequest = {
    type: 'request',
    id: pair.request.request_id,
    timestamp: pair.request.timestamp,
    method: pair.request.method || 'POST',
    url: pair.request.url || '',
    headers: pair.request.headers || {},
    body: pair.request.body,
  };

  const rawResponse: RawResponse | null = pair.response
    ? {
        type: 'response',
        request_id: pair.response.request_id,
        timestamp: pair.response.timestamp,
        status_code: pair.response.status_code || 0,
        latency_ms: pair.response.latency_ms || 0,
        body: pair.response.body,
      }
    : null;

  let responseContent: unknown = rawResponse?.body;
  const usageData: unknown = extractUsagePayload(rawResponse?.body);

  try {
    const responsesFormat = isOpenAIResponsesFormat(rawRequest.body, rawRequest.url);
    const geminiFormat = !responsesFormat && isGeminiFormat(rawRequest.body, rawRequest.url);
    const openAIFormat = !responsesFormat && !geminiFormat && isOpenAIFormat(rawRequest.body);
    const normalized = responsesFormat
      ? normalizeOpenAIResponsesRequest(rawRequest.body)
      : geminiFormat
        ? normalizeGeminiRequest(rawRequest.body, rawRequest.url, rawResponse?.body)
        : openAIFormat
          ? normalizeOpenAIRequest(rawRequest.body)
          : normalizeAnthropicRequest(rawRequest.body);

    if (responsesFormat) {
      // Responses API: extract blocks from the output items array
      if (isRecord(rawResponse?.body) && Array.isArray(rawResponse.body.output)) {
        const blocks: Record<string, unknown>[] = [];
        rawResponse.body.output.forEach((item) => {
          if (!isRecord(item)) return;
          if (item.type === 'message') {
            const content = Array.isArray(item.content) ? item.content : [];
            content.forEach((part) => {
              if (!isRecord(part)) return;
              // Refusal parts carry the text in `refusal` instead of `text`
              if (part.type === 'refusal' && typeof part.refusal === 'string' && part.refusal) {
                blocks.push({ type: 'text', text: part.refusal });
                return;
              }
              if (typeof part.text === 'string' && part.text) {
                blocks.push({ type: 'text', text: part.text });
              }
            });
          } else if (item.type === 'function_call') {
            blocks.push(normalizeResponsesFunctionCall(item));
          } else if (item.type === 'reasoning') {
            const summary = Array.isArray(item.summary) ? item.summary : [];
            const text = summary
              .map((part) => (isRecord(part) && typeof part.text === 'string' ? part.text : ''))
              .join('\n')
              .trim();
            blocks.push({ type: 'thinking', thinking: text });
          }
        });
        if (blocks.length > 0) {
          responseContent = blocks;
        }
      }
    } else if (geminiFormat) {
      const blocks = extractGeminiResponseBlocks(rawResponse?.body);
      if (blocks.length > 0) {
        responseContent = blocks;
      }
    } else if (openAIFormat) {
      if (isRecord(rawResponse?.body) && Array.isArray(rawResponse.body.choices)) {
        const choice = rawResponse.body.choices[0];
        if (isRecord(choice) && isRecord(choice.message)) {
          const msg = choice.message;
          if (Array.isArray(msg.tool_calls)) {
            const blocks: Record<string, unknown>[] = [];
            if (msg.content) {
              blocks.push({ type: 'text', text: msg.content });
            }
            msg.tool_calls.forEach((tc) => {
              if (!isRecord(tc) || !isRecord(tc.function)) return;
              const argsRaw = asString(tc.function.arguments, '');
              let input: unknown = {};
              if (argsRaw) {
                try {
                  input = JSON.parse(argsRaw);
                } catch {
                  input = { error: 'Failed to parse arguments', raw: argsRaw };
                }
              }
              blocks.push({
                type: 'tool_use',
                name: asString(tc.function.name, 'unknown'),
                input,
                id: tc.id,
              });
            });
            responseContent = blocks;
          } else {
            responseContent = msg.content;
          }
        }
      }
    } else if (isRecord(rawResponse?.body)) {
      responseContent = 'content' in rawResponse.body ? (rawResponse.body as Record<string, unknown>).content : rawResponse.body;
    }

    const { system, messages, tools, model } = normalized;
    const systemPromptKey = extractProviderTextContent(system);

    return {
      id: rawRequest.id || `${fallbackSessionId}-${sequenceId || index + 1}`,
      sequenceId: sequenceId || String(index + 1).padStart(5, '0'),
      timestamp: rawRequest.timestamp || new Date().toISOString(),
      latencyMs: rawResponse?.latency_ms || 0,
      statusCode: rawResponse?.status_code || 0,
      model,
      systemPromptKey,
      toolNames: [],
      hasFullDetails: true,
      systemPrompt: system,
      messages,
      tools,
      responseContent,
      usage: normalizeUsageMetrics(usageData),
      rawRequest,
      rawResponse,
    };
  } catch (e) {
    console.error(`Error processing request ${index} in session ${fallbackSessionId}`, e);
    return null;
  }
};

export const normalizeSessionOverview = (overview: SessionOverview): Session => {
  const exchanges: NormalizedExchange[] = overview.exchanges.map((exchange) => ({
    id: exchange.id || `${overview.id}-${exchange.sequence_id}`,
    sequenceId: exchange.sequence_id,
    timestamp: exchange.timestamp || new Date().toISOString(),
    latencyMs: exchange.latency_ms || 0,
    statusCode: exchange.status_code || 0,
    model: exchange.model || 'unknown-model',
    systemPromptKey: exchange.system_prompt_key || '',
    toolNames: exchange.tool_names || [],
    hasFullDetails: false,
    systemPrompt: undefined,
    messages: [],
    tools: [],
    responseContent: null,
    usage: normalizeUsageMetrics(exchange.usage),
    rawRequest: {
      type: 'request',
      id: exchange.id || `${overview.id}-${exchange.sequence_id}`,
      timestamp: exchange.timestamp || new Date().toISOString(),
      method: exchange.request_method || 'POST',
      url: exchange.request_url || '',
      headers: {},
      body: null,
    },
    rawResponse: exchange.has_response
      ? {
          type: 'response',
          request_id: exchange.id,
          timestamp: exchange.timestamp || new Date().toISOString(),
          status_code: exchange.status_code || 0,
          latency_ms: exchange.latency_ms || 0,
          body: null,
        }
      : null,
  }));

  return {
    id: overview.id,
    name: overview.id,
    exchanges,
  };
};

export const normalizeExchangeDetail = (detail: ExchangeDetail, sessionId: string): NormalizedExchange | null => {
  const normalized = normalizeExchangePair(detail.pair, Number(detail.sequence_id) - 1, sessionId, detail.sequence_id);
  if (!normalized) return null;
  normalized.id = detail.id || normalized.id;
  return normalized;
};

export const mergeExchangeDetail = (
  session: Session,
  detailedExchange: NormalizedExchange
): Session => ({
  ...session,
  exchanges: session.exchanges.map((exchange) =>
    exchange.sequenceId === detailedExchange.sequenceId
      ? {
          ...exchange,
          ...detailedExchange,
          systemPromptKey: exchange.systemPromptKey || detailedExchange.systemPromptKey,
          toolNames: exchange.toolNames.length > 0 ? exchange.toolNames : detailedExchange.toolNames,
          hasFullDetails: true,
        }
      : exchange
  ),
});

export const formatTimestamp = (iso: string) => {
  if (!iso) return '--:--:--';
  try {
    const date = new Date(iso);
    return date.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' });
  } catch {
    return iso;
  }
};

export const formatDuration = (ms: number) => {
  if (!Number.isFinite(ms) || ms <= 0) return '0s';

  const totalSeconds = Math.floor(ms / 1000);
  if (totalSeconds < 1) return '<1s';
  if (totalSeconds < 60) return `${totalSeconds}s`;

  const minutes = Math.floor(totalSeconds / 60);
  const seconds = totalSeconds % 60;
  if (minutes < 60) return seconds > 0 ? `${minutes}m ${seconds}s` : `${minutes}m`;

  const hours = Math.floor(minutes / 60);
  const remainingMinutes = minutes % 60;
  return remainingMinutes > 0 ? `${hours}h ${remainingMinutes}m` : `${hours}h`;
};
