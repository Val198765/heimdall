/* Shared types and code-snippet generators for the API reference guide. */

export type HttpMethod = "GET" | "POST" | "PUT" | "DELETE";

export type EndpointTag = "under-construction" | "blocked" | "destructive" | "persists" | "job";

export type ParamLocation = "path" | "query" | "body";

export type ParamDoc = {
  name: string;
  in?: ParamLocation;
  type: string;
  required?: boolean;
  note: string;
};

export type EndpointDoc = {
  id: string;
  method: HttpMethod;
  path: string;
  summary: string;
  description?: string;
  tag?: EndpointTag;
  /** Example query string (without the leading "?") used in generated cURL / fetch snippets. */
  requestQuery?: string;
  /** Pretty-printed JSON request body for POST/PUT endpoints. */
  requestBody?: string;
  /** Pretty-printed JSON response (or a description for binary downloads). */
  response: string;
  responseNote?: string;
  params?: ParamDoc[];
  notes?: string[];
  curlOverride?: string;
  fetchOverride?: string;
};

export type WorkflowStep = {
  title: string;
  detail: string;
  code?: string;
};

export type Workflow = {
  title: string;
  tone?: string;
  steps: WorkflowStep[];
  footnote?: string;
};

export type SectionId =
  | "quickstart"
  | "projects"
  | "research"
  | "libraries"
  | "accounting"
  | "live"
  | "ml-models"
  | "market-data"
  | "agent-mcp"
  | "errors"
  | "e2e";

export type SectionMeta = {
  id: SectionId;
  eyebrow: string;
  title: string;
  summary: string;
  workflows?: Workflow[];
};

export type EndpointSection = SectionMeta & {
  endpoints: EndpointDoc[];
};

export const API_BASE_DISPLAY = "http://localhost:8000/api";

/** Pretty-print any JSON-serialisable value for use in a documentation code block. */
export function j(value: unknown): string {
  return JSON.stringify(value, null, 2);
}

const URL_VALUES: Record<string, string> = {
  project_id: "a1b2c3d4e5f6",
  strategy_id: "st_7c1d2e3f4a5b",
  portfolio_id: "pf_9a8b7c6d5e4f",
  notebook_id: "nb_4e5f6a7b8c9d",
  run_id: "9f8e7d6c5b4a",
  job_id: "3c2b1a0f9e8d",
  book_id: "main",
  index_name: "S%26P%20TSX%2060",
  symbol: "RY.ca",
  identifier: "tsx_momentum_ridge",
  action_id: "pa_5d6e7f8a9b0c",
};

const VAR_VALUES: Record<string, string> = {
  project_id: "a1b2c3d4e5f6",
  strategy_id: "st_7c1d2e3f4a5b",
  portfolio_id: "pf_9a8b7c6d5e4f",
  notebook_id: "nb_4e5f6a7b8c9d",
  run_id: "9f8e7d6c5b4a",
  job_id: "3c2b1a0f9e8d",
  book_id: "main",
  index_name: "S&P TSX 60",
  symbol: "RY.ca",
  identifier: "tsx_momentum_ridge",
  action_id: "pa_5d6e7f8a9b0c",
};

export function camel(name: string): string {
  return name.replace(/_([a-z])/g, (_match, letter: string) => letter.toUpperCase());
}

function fillPath(path: string): string {
  return path.replace(/\{(\w+)\}/g, (_match, name: string) => URL_VALUES[name] ?? name);
}

export function ep(doc: Omit<EndpointDoc, "id">): EndpointDoc {
  const slug = doc.path
    .replace(/[^a-zA-Z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .toLowerCase();
  return { ...doc, id: `${doc.method.toLowerCase()}-${slug}` };
}

export function buildCurl(endpoint: EndpointDoc): string {
  if (endpoint.curlOverride) return endpoint.curlOverride;
  const url =
    API_BASE_DISPLAY +
    fillPath(endpoint.path) +
    (endpoint.requestQuery ? `?${endpoint.requestQuery}` : "");
  const methodFlag = endpoint.method === "GET" ? "" : ` -X ${endpoint.method}`;
  let out = `curl -s${methodFlag} "${url}"`;
  if (endpoint.requestBody) {
    out += ` -H "Content-Type: application/json" -d '${endpoint.requestBody}'`;
  }
  return out;
}

function buildUrlExpr(path: string, requestQuery?: string): { decls: string[]; expr: string } {
  if (!path.includes("{")) {
    const url = API_BASE_DISPLAY + path + (requestQuery ? `?${requestQuery}` : "");
    return { decls: [], expr: JSON.stringify(url) };
  }
  const decls: string[] = [];
  const seen = new Set<string>();
  const pieces: string[] = [];
  const re = /\{(\w+)\}/g;
  let last = 0;
  let match: RegExpExecArray | null;
  while ((match = re.exec(path)) !== null) {
    pieces.push(JSON.stringify(API_BASE_DISPLAY + path.slice(last, match.index)));
    const name = match[1];
    if (!seen.has(name)) {
      seen.add(name);
      decls.push(`const ${camel(name)} = ${JSON.stringify(VAR_VALUES[name] ?? name)};`);
    }
    pieces.push(`encodeURIComponent(${camel(name)})`);
    last = match.index + match[0].length;
  }
  const tail = path.slice(last) + (requestQuery ? `?${requestQuery}` : "");
  if (tail) pieces.push(JSON.stringify(tail));
  return { decls, expr: pieces.join(" + ") };
}

export function buildFetch(endpoint: EndpointDoc): string {
  if (endpoint.fetchOverride) return endpoint.fetchOverride;
  const { decls, expr } = buildUrlExpr(endpoint.path, endpoint.requestQuery);
  const lines: string[] = [...decls];
  if (endpoint.requestBody) {
    lines.push(`const payload = ${endpoint.requestBody};`);
    lines.push(`const res = await fetch(${expr}, {`);
    lines.push(`  method: "${endpoint.method}",`);
    lines.push('  headers: { "Content-Type": "application/json" },');
    lines.push("  body: JSON.stringify(payload),");
    lines.push("});");
  } else if (endpoint.method === "GET") {
    lines.push(`const res = await fetch(${expr});`);
  } else {
    lines.push(`const res = await fetch(${expr}, { method: "${endpoint.method}" });`);
  }
  lines.push("if (!res.ok) {");
  lines.push("  const err = await res.json().catch(() => ({}));");
  lines.push(
    '  throw new Error(typeof err.detail === "string" ? err.detail : "HTTP " + res.status);',
  );
  lines.push("}");
  lines.push("const data = await res.json();");
  lines.push("console.log(data);");
  return lines.join("\n");
}

/** Small helper for tabbed cURL / TypeScript examples inside long-form runbooks. */
export type SnippetPair = { curl: string; ts: string };
