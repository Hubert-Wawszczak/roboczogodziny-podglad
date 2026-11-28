import { readFile } from "node:fs/promises";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const INDEX_PATH = join(dirname(fileURLToPath(import.meta.url)), "../data/api-index.json");
const SEARCH_LIMIT = 50;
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

async function loadIndex() {
  if (!cached) cached = JSON.parse(await readFile(INDEX_PATH, "utf8"));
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

async function callTool(name, args) {
  const index = await loadIndex();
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

function rpcResult(id, result) {
  return Response.json({ jsonrpc: "2.0", id, result }, { headers: { "cache-control": "no-store" } });
}

function rpcError(id, code, message) {
  return Response.json(
    { jsonrpc: "2.0", id, error: { code, message } },
    { status: 200, headers: { "cache-control": "no-store" } },
  );
}

export async function GET() {
  return Response.json({
    name: "roboczogodziny",
    transport: "mcp",
    endpoint: "/api/mcp",
    tools: TOOLS.map((tool) => tool.name),
  });
}

export async function POST(request) {
  let body;
  try {
    body = await request.json();
  } catch {
    return rpcError(null, -32700, "Nieczytelny JSON.");
  }
  const messages = Array.isArray(body) ? body.slice(0, 20) : [body];
  const responses = [];
  for (const message of messages) {
    if (!message || message.jsonrpc !== "2.0" || typeof message.method !== "string") {
      responses.push({ jsonrpc: "2.0", id: message?.id ?? null, error: { code: -32600, message: "Niepoprawne żądanie." } });
      continue;
    }
    if (message.id === undefined) continue;
    const { id, method, params } = message;
    if (method === "initialize") {
      responses.push({
        jsonrpc: "2.0",
        id,
        result: {
          protocolVersion: params?.protocolVersion || "2025-03-26",
          capabilities: { tools: {} },
          serverInfo: { name: "roboczogodziny", version: "1" },
          instructions: "Zrzut roboczogodzin. Pusta godzina zostaje pusta.",
        },
      });
    } else if (method === "ping") {
      responses.push({ jsonrpc: "2.0", id, result: {} });
    } else if (method === "tools/list") {
      responses.push({ jsonrpc: "2.0", id, result: { tools: TOOLS } });
    } else if (method === "tools/call") {
      const result = await callTool(params?.name, params?.arguments);
      responses.push({ jsonrpc: "2.0", id, result });
    } else {
      responses.push({ jsonrpc: "2.0", id, error: { code: -32601, message: "Nieznana metoda." } });
    }
  }
  if (!responses.length) return new Response(null, { status: 202 });
  if (Array.isArray(body)) return Response.json(responses, { headers: { "cache-control": "no-store" } });
  const first = responses[0];
  if (first.error) return rpcError(first.id, first.error.code, first.error.message);
  return rpcResult(first.id, first.result);
}
