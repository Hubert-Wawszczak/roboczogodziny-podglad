const SEARCH_LIMIT = 50;
const MAX_BODY = 65536;
const PUBLIC_INDEX = "https://roboczogodziny.apps.grok.bot/data/api-index.json";
let cached = null;

function fold(value) {
  return String(value ?? "")
    .normalize("NFKD")
    .replace(/\p{M}/gu, "")
    .toLowerCase()
    .replace(/ł/g, "l")
    .replace(/\u00a0/g, " ")
    .replace(/[_\-.]/g, " ")
    .replace(/\s+/g, " ")
    .trim();
}

async function loadIndex(request) {
  if (cached) return cached;
  const origin = new URL(request.url).origin;
  const local = new URL("/data/api-index.json", origin).href;
  let response = await fetch(local);
  if (!response.ok && local !== PUBLIC_INDEX) response = await fetch(PUBLIC_INDEX);
  if (!response.ok) throw new Error("brak katalogu");
  cached = await response.json();
  return cached;
}

function clamp(value, upper) {
  const number = Number(value);
  if (!Number.isFinite(number) || number < 1) return 1;
  return Math.min(Math.floor(number), upper);
}

function matching(index, args) {
  const needle = fold(args.tekst);
  const from = String(args.data_od || "");
  const to = String(args.data_do || "");
  return index.katalog.filter((item) => {
    const published = item.publikacja || "";
    if ((from || to) && !published) return false;
    if (from && published < from) return false;
    if (to && published > to) return false;
    if (!needle) return true;
    return fold([item.organizacja, item.miasto, item.tytul].join(" ")).includes(needle);
  });
}

function toolResult(value, isError = false) {
  return {
    content: [{ type: "text", text: JSON.stringify(value) }],
    isError,
  };
}

const TOOLS = [
  {
    name: "info",
    description: "Fraza, stempel zrzutu oraz liczby postępowań, wierszy i pustych godzin.",
    inputSchema: { type: "object", properties: {}, additionalProperties: false },
  },
  {
    name: "szukaj",
    description: "Szuka postępowań po organizacji, mieście albo tytule. Zwraca sumę godzin i liczbę pustych komórek.",
    inputSchema: {
      type: "object",
      properties: {
        tekst: { type: "string" },
        data_od: { type: "string" },
        data_do: { type: "string" },
        limit: { type: "integer" },
      },
      additionalProperties: false,
    },
  },
  {
    name: "suma",
    description: "Suma godzin dla filtra szukaj. Puste komórki nie wchodzą do sumy i są policzone osobno.",
    inputSchema: {
      type: "object",
      properties: {
        tekst: { type: "string" },
        data_od: { type: "string" },
        data_do: { type: "string" },
      },
      additionalProperties: false,
    },
  },
];

async function callTool(request, name, args) {
  const index = await loadIndex(request);
  const query = args && typeof args === "object" ? args : {};
  if (String(query.tekst || "").length > 200) return toolResult({ blad: "Tekst jest za długi." }, true);
  if (name === "info") {
    return toolResult({
      fraza: index.fraza,
      stempel: index.stempel,
      postepowania: index.postepowania,
      postepowania_z_wierszami: index.postepowania_z_wierszami,
      postepowania_bez_wierszy: index.postepowania_bez_wierszy,
      wiersze: index.wiersze,
      puste_godziny: index.puste_godziny,
    });
  }
  if (name === "szukaj" || name === "suma") {
    if (!fold(query.tekst) && !query.data_od && !query.data_do) {
      return toolResult({ blad: "Podaj tekst albo zakres dat publikacji (RRRR-MM-DD)." }, true);
    }
    const found = matching(index, query);
    if (name === "suma") {
      return toolResult({
        dopasowane_postepowania: found.length,
        wiersze: found.reduce((sum, item) => sum + item.wiersze, 0),
        suma_godzin: Math.round(found.reduce((sum, item) => sum + item.suma_godzin, 0) * 100) / 100,
        puste_godziny: found.reduce((sum, item) => sum + item.puste_godziny, 0),
      });
    }
    const page = found.slice(0, clamp(query.limit ?? 20, SEARCH_LIMIT));
    return toolResult({ dopasowane: found.length, zwrocone: page.length, postepowania: page });
  }
  return toolResult({ blad: "Nie ma takiego narzędzia." }, true);
}

function jsonResponse(body, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json", "cache-control": "no-store" },
  });
}

function rpcError(id, code, message, status = 200) {
  return jsonResponse({ jsonrpc: "2.0", id, error: { code, message } }, status);
}

function preferJson(request) {
  const accept = (request.headers.get("accept") || "").toLowerCase();
  if (!accept || accept.includes("*/*") || accept.includes("application/json")) return true;
  if (accept.includes("text/event-stream")) return false;
  return null;
}

function reply(request, payload, status = 200) {
  const json = preferJson(request);
  if (json === null) return new Response(null, { status: 406, headers: { allow: "POST" } });
  if (json) return jsonResponse(payload, status);
  const body = `event: message\ndata: ${JSON.stringify(payload)}\n\n`;
  return new Response(body, {
    status,
    headers: { "content-type": "text/event-stream", "cache-control": "no-store" },
  });
}

function protocolVersion(params) {
  const requested = String(params?.protocolVersion || "");
  return /^\d{4}-\d{2}-\d{2}$/.test(requested) ? requested : "2025-03-26";
}

export async function GET() {
  return new Response(null, { status: 405, headers: { allow: "POST" } });
}

export async function POST(request) {
  const declared = Number(request.headers.get("content-length") || 0);
  if (Number.isFinite(declared) && declared > MAX_BODY) {
    return new Response("Za duże żądanie.", { status: 413 });
  }
  const type = (request.headers.get("content-type") || "").toLowerCase();
  if (!type.includes("application/json")) {
    return rpcError(null, -32600, "Treść musi być JSON.", 415);
  }
  const raw = await request.text();
  if (raw.length > MAX_BODY) return new Response("Za duże żądanie.", { status: 413 });
  let message;
  try {
    message = JSON.parse(raw);
  } catch {
    return rpcError(null, -32700, "Nieczytelny JSON.");
  }
  if (Array.isArray(message) || !message || typeof message !== "object") {
    return rpcError(null, -32600, "Oczekiwano jednego komunikatu JSON-RPC.");
  }
  if (message.jsonrpc !== "2.0" || typeof message.method !== "string") {
    return rpcError(message.id ?? null, -32600, "Niepoprawne żądanie.");
  }
  if (message.id === undefined) return new Response(null, { status: 202 });

  const { id, method, params } = message;
  if (method === "initialize") {
    return reply(request, {
      jsonrpc: "2.0",
      id,
      result: {
        protocolVersion: protocolVersion(params),
        capabilities: { tools: {} },
        serverInfo: { name: "roboczogodziny", version: "1" },
        instructions: "Zrzut roboczogodzin. Pusta godzina zostaje pusta. Logowanie nie jest potrzebne.",
      },
    });
  }
  if (method === "ping") return reply(request, { jsonrpc: "2.0", id, result: {} });
  if (method === "tools/list") return reply(request, { jsonrpc: "2.0", id, result: { tools: TOOLS } });
  if (method === "tools/call") {
    try {
      const result = await callTool(request, params?.name, params?.arguments);
      return reply(request, { jsonrpc: "2.0", id, result });
    } catch {
      return rpcError(id, -32603, "Katalog jest chwilowo niedostępny.");
    }
  }
  return rpcError(id, -32601, "Nieznana metoda.");
}
