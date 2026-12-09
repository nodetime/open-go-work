// A --server value may carry a path prefix (https://host/ogw); URLs are appended to it, never replace it.
export function serverEndpoint(server: string, path: string): URL {
  const base = server.endsWith("/") ? server : `${server}/`;
  return new URL(path.replace(/^\/+/, ""), base);
}

export function websocketEndpoint(server: string, wsPath: string): URL {
  const url = serverEndpoint(server, wsPath);
  // http->ws and https->wss are both special-scheme switches, which WHATWG URL allows.
  url.protocol = url.protocol === "https:" ? "wss:" : "ws:";
  return url;
}
