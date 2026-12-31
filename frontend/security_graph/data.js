// The only file that knows where data comes from. A hosted version replaces this one.
// A restart changes the address and the token, so reloading the old page is never enough.
const REOPEN = "Open the graph again: run /agent-memory-security:graph in Claude Code, or ask Claude in the desktop app "
  + "to open your memory graph. If you started the server in a terminal, use the newest link it printed.";

export class LinkExpired extends Error {}

// The link carries a token after "#". Keep it for this tab only, and out of the address bar and history.
function takeToken() {
  const token = new URLSearchParams(location.hash.slice(1)).get("token");
  if (!token) return false;
  sessionStorage.setItem("token", token);
  history.replaceState(null, "", location.pathname);
  return true;
}
takeToken();
// Opening a new link in a tab that already shows the page changes only the "#" part, so reload by hand.
addEventListener("hashchange", () => { if (takeToken()) location.reload(); });

async function get(path, args = {}) {
  const query = new URLSearchParams(Object.entries(args).filter(([, v]) => v));
  let response;
  try {
    response = await fetch(`/api/${path}?${query}`, { headers: { "X-Token": sessionStorage.getItem("token") ?? "" } });
  } catch {
    throw new Error(`The local server has stopped. ${REOPEN}`);
  }
  if (response.status === 401) {
    sessionStorage.removeItem("token");
    throw new LinkExpired(`This page's link is missing its token or is out of date. ${REOPEN}`);
  }
  if (response.status === 503) throw new Error("No memories recorded yet.");
  if (!response.ok) throw new Error("Could not read the graph.");
  return response.json();
}

export const getGraph = (project) => get("graph", { project });
export const getTrace = (node) => get("trace", { node });
export const getStatus = () => get("status");
