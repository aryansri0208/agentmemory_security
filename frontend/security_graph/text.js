// Reads a memory's text for display. It returns plain data. The page turns that into text nodes, never HTML.

// Splits off the block of fields at the top, such as "description: ...".
export function readMemory(text) {
  const head = text.match(/^\s*---\r?\n([\s\S]*?)\r?\n---[ \t]*(?:\r?\n|$)/), fields = {};
  let key;
  for (const line of head ? head[1].split(/\r?\n/) : []) {
    const item = line.match(/^\s*-\s+(.*)$/), field = line.match(/^\s*([\w-]+):\s*(.*)$/);
    if (item && key) fields[key].push(bare(item[1]));
    else if (field) {
      key = field[1].toLowerCase();
      const list = field[2].match(/^\[(.*)\]$/);
      fields[key] = (list ? list[1].split(",") : [field[2]]).map(bare).filter(Boolean);
    }
  }
  return { fields, body: head ? text.slice(head[0].length).trim() : text.trim() };
}
const bare = (s) => s.trim().replace(/^(["'])(.*)\1$/, "$2");

// Markdown blocks: heading, item, quote, code and text.
export function blocks(body) {
  const out = [];
  let code = null, open = false; // open: the next plain line continues the last block
  for (const line of body.split(/\r?\n/)) {
    if (/^\s*```/.test(line)) {
      if (code) { out.push({ type: "code", text: code.join("\n") }); code = null; } else code = [];
      open = false;
      continue;
    }
    if (code) { code.push(line); continue; }
    const match = [["heading", /^#{1,6}\s+(.*)$/], ["item", /^\s*(?:[-*+]|\d+[.)])\s+(.*)$/], ["quote", /^>\s?(.*)$/]]
      .map(([type, pattern]) => [type, line.match(pattern)]).find(([, m]) => m);
    if (match) { out.push({ type: match[0], text: match[1][1] }); open = match[0] !== "heading"; }
    else if (!line.trim() || /^\s*([-*_])(\s*\1){2,}\s*$/.test(line)) open = false;
    else if (open) out.at(-1).text += ` ${line.trim()}`;
    else { out.push({ type: "text", text: line.trim() }); open = true; }
  }
  if (code) out.push({ type: "code", text: code.join("\n") });
  return out;
}

// Bold, code and links inside a line. Links show where they lead but cannot be clicked.
export function inline(text) {
  const out = [];
  let last = 0;
  for (const m of text.matchAll(/\*\*([^*]+)\*\*|`([^`]+)`|\[\[([^\]|]+)(?:\|([^\]]+))?\]\]|\[([^\]]+)\]\(([^)\s]+)\)/g)) {
    if (m.index > last) out.push({ type: "plain", text: text.slice(last, m.index) });
    if (m[1]) out.push({ type: "bold", text: m[1] });
    else if (m[2]) out.push({ type: "code", text: m[2] });
    else if (m[3]) out.push({ type: "memory", text: m[4] ?? m[3] });
    else out.push({ type: "plain", text: `${m[5]} (${m[6]})` });
    last = m.index + m[0].length;
  }
  if (last < text.length) out.push({ type: "plain", text: text.slice(last) });
  return out;
}
