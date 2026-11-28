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

function requestFrom(req) {
  const chunks = [];
  return new Promise((resolve, reject) => {
    req.on("data", (chunk) => chunks.push(chunk));
    req.on("end", () => {
      const body = Buffer.concat(chunks);
      const url = new URL(req.url || "/", `http://127.0.0.1:${PORT}`);
      resolve(new Request(url, {
        method: req.method,
        headers: req.headers,
        body: req.method === "GET" || req.method === "HEAD" ? undefined : body,
      }));
    });
    req.on("error", reject);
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
    const request = await requestFrom(req);
    if (req.method === "GET") return send(res, await GET(request));
    if (req.method === "POST") return send(res, await POST(request));
    res.writeHead(405, { allow: "GET, POST" });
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
