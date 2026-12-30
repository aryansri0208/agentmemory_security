// The only file that knows where data comes from. A hosted version replaces this one.
async function get(path, args = {}) {
  const query = new URLSearchParams(Object.entries(args).filter(([, v]) => v));
  let response;
  try {
    response = await fetch(`/api/${path}?${query}`);
  } catch {
    throw new Error("The local server has stopped. Start it again, then reload this page.");
  }
  if (response.status === 503) throw new Error("No memories recorded yet.");
  if (!response.ok) throw new Error("Could not read the graph.");
  return response.json();
}

export const getGraph = (project) => get("graph", { project });
export const getTrace = (node) => get("trace", { node });
export const getStatus = () => get("status");
