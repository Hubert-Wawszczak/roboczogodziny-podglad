import { createServer } from "node:http";
import { readFile } from "node:fs/promises";
import { extname, join, sep } from "node:path";
import { fileURLToPath } from "node:url";
import { GET, POST } from "./api/mcp.js";

const ROOT = fileURLToPath(new URL(".", import.meta.url));
const PORT = Number(process.env.PORT || 8766);
const TYPES = {
  ".html": "text/html; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".js": "text/javascript; charset=utf-8",
  ".json": "application/json; charset=utf-8",
  ".svg": "image/svg+xml",
};

const MAX_BODY = 65536;

function requestFrom(req) {
  const chunks = [];
  let size = 0;
  let settled = false;
  return new Promise((resolve, reject) => {
    const fail = (error) => {
      if (settled) return;
      settled = true;
      reject(error);
    };
    req.on("data", (chunk) => {
      size += chunk.length;
      if (size > MAX_BODY) {
        req.pause();
        const error = new Error("too-large");
        error.status = 413;
        fail(error);
        return;
      }
      chunks.push(chunk);
    });
    req.on("end", () => {
      if (settled) return;
      settled = true;
      const body = Buffer.concat(chunks);
      const url = new URL(req.url || "/", `http://127.0.0.1:${PORT}`);
      resolve(new Request(url, {
        method: req.method,
        headers: req.headers,
        body: req.method === "GET" || req.method === "HEAD" ? undefined : body,
      }));
    });
    req.on("error", fail);
  });
}

async function send(res, response) {
  const headers = Object.fromEntries(response.headers.entries());
  res.writeHead(response.status, headers);
  res.end(Buffer.from(await response.arrayBuffer()));
}

const server = createServer(async (req, res) => {
  const url = new URL(req.url || "/", `http://127.0.0.1:${PORT}`);
  if (url.pathname === "/api/mcp") {
    let request;
    try {
      request = await requestFrom(req);
    } catch (error) {
      res.writeHead(error.status || 400);
      res.end(error.status === 413 ? "Za duże żądanie." : "");
      return;
    }
    if (req.method === "GET") return send(res, await GET(request));
    if (req.method === "POST") return send(res, await POST(request));
    res.writeHead(405, { allow: "POST" });
    res.end();
    return;
  }
  let relative = decodeURIComponent(url.pathname);
  if (relative === "/") relative = "index.html";
  else relative = relative.replace(/^\/+/, "");
  if (!relative || relative.includes("..") || relative.includes("\0")) {
    res.writeHead(404);
    res.end();
    return;
  }
  const file = join(ROOT, relative);
  const root = ROOT.endsWith(sep) ? ROOT : ROOT + sep;
  if (file !== ROOT && !file.startsWith(root)) {
    res.writeHead(404);
    res.end();
    return;
  }
  try {
    const data = await readFile(file);
    res.writeHead(200, { "content-type": TYPES[extname(file)] || "application/octet-stream" });
    res.end(data);
  } catch {
    res.writeHead(404);
    res.end();
  }
});

server.listen(PORT, "127.0.0.1", () => {
  console.log(`http://127.0.0.1:${PORT}`);
});
