// A tiny static server for the player and the generated HLS. Local only.
import { createReadStream, statSync } from "node:fs";
import { createServer } from "node:http";
import { extname, join, normalize, resolve } from "node:path";

const root = resolve(import.meta.dirname, "..");
const mounts = {
  "/media/": join(root, "media", "out", "hls"),
  "/hls.js/": join(root, "node_modules", "hls.js", "dist"),
  "/": join(root, "player"),
};
const types = {
  ".html": "text/html; charset=utf-8",
  ".js": "text/javascript",
  ".mjs": "text/javascript",
  ".m3u8": "application/vnd.apple.mpegurl",
  ".ts": "video/mp2t",
  ".vtt": "text/vtt",
};

function locate(urlPath) {
  for (const [prefix, dir] of Object.entries(mounts)) {
    if (!urlPath.startsWith(prefix)) continue;
    const file = normalize(join(dir, urlPath.slice(prefix.length) || "index.html"));
    if (!file.startsWith(dir)) return null; // no ../ out of the mount
    return file;
  }
  return null;
}

const port = Number(process.env.PORT ?? 8600);
// SEGMENT_DELAY_MS slows every segment, as an overloaded origin would: the load
// test must fail when it's set high enough.
const segmentDelay = Number(process.env.SEGMENT_DELAY_MS ?? 0);
createServer((req, res) => {
  const path = decodeURIComponent(new URL(req.url, "http://x").pathname);
  const file = locate(path);
  let size;
  try {
    size = file && statSync(file).isFile() ? statSync(file).size : null;
  } catch {
    size = null;
  }
  if (size === null) {
    res.writeHead(404).end("not found");
    return;
  }
  if (segmentDelay > 0 && file.endsWith(".ts")) {
    setTimeout(() => send(res, file, size), segmentDelay);
    return;
  }
  send(res, file, size);
}).listen(port, "127.0.0.1", () => console.log(`player on http://127.0.0.1:${port}`));

function send(res, file, size) {
  res.writeHead(200, {
    "Content-Type": types[extname(file)] ?? "application/octet-stream",
    "Content-Length": size,
    "Cache-Control": "no-store",
  });
  createReadStream(file).pipe(res);
}
