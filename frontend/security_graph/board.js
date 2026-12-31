// The Claude chats view: sources on the left, memories in one card per folder. Pure logic.
import { BOX, clean } from "./model.js";

const HEADING = 34, ROW = 52, PAD = 12, CARD_GAP = 22, COLUMN_GAP = 64, SOURCE_GAP = 90;
const CARD = BOX.width + 2 * PAD;

// Where a memory sits and what to call it. The folder is "" at the top level, and null when Claude gave no path.
export function placeOf(node) {
  return { folder: node.data.reported_folder == null ? null : clean(node.data.reported_folder), name: title(node.label) };
}

// "/work/garden-plan.md" and "garden-plan" both read as "Garden plan". Anything with spaces stays as it is.
export function title(text) {
  const label = clean(text);
  if (/\s/.test(label)) return label;
  const words = label.split("/").pop().replace(/\.md$/, "").replace(/[-_]+/g, " ").trim();
  return words ? words[0].toUpperCase() + words.slice(1) : label || "(no name)";
}

export const folderName = (folder) => (folder === null ? "No folder" : folder.split("/").slice(-2).join(" / ") || "Top level");

export function folders(memories) {
  const found = new Map();
  for (const n of memories) found.set(n.folder, [...(found.get(n.folder) ?? []), n]);
  const names = new Intl.Collator(undefined, { numeric: true });
  for (const list of found.values()) list.sort((a, b) => names.compare(a.name, b.name));
  return [...found].sort(([a, x], [b, y]) => y.length - x.length || names.compare(a ?? "", b ?? ""));
}

// Deal cards into columns, always onto the shortest. Long folders continue on another card.
function deal(groups, count, most) {
  const cards = groups.flatMap(([folder, list]) => {
    const parts = Math.ceil(list.length / most), size = Math.ceil(list.length / parts);
    return Array.from({ length: parts }, (_, i) => ({ folder, part: i, ids: list.slice(i * size, (i + 1) * size).map((n) => n.id) }));
  });
  const heights = Array(count).fill(0);
  for (const card of cards) {
    const column = heights.indexOf(Math.min(...heights));
    Object.assign(card, { column, top: heights[column], height: HEADING + card.ids.length * ROW + PAD - (ROW - BOX.height) });
    heights[column] += card.height + CARD_GAP;
  }
  return { cards, height: Math.max(...heights) - CARD_GAP };
}

export function board(memories, sources, view) {
  const groups = folders(memories), left = sources.length ? BOX.width + SOURCE_GAP : 0;
  let best;
  for (let count = 1; count <= Math.max(1, memories.length); count++) {
    const { cards, height } = deal(groups, count, Math.max(15, Math.ceil(memories.length / count)));
    const width = left + count * CARD + (count - 1) * COLUMN_GAP;
    const zoom = Math.min(1.15, view.width / width, view.height / height);
    if (!best || zoom > best.zoom + 0.01) best = { cards, height, count, zoom };
  }
  const positions = new Map(), frames = [];
  sources.forEach((id, i) => positions.set(id, { x: BOX.width / 2, y: best.height / 2 + (i - (sources.length - 1) / 2) * 64 }));
  for (const { folder, part, ids, column, top, height } of best.cards) {
    const x = left + column * (CARD + COLUMN_GAP) + CARD / 2;
    frames.push({ id: `folder|${folder}|${part}`, folder, part, ids, x, y: top + height / 2, width: CARD, height });
    ids.forEach((id, i) => positions.set(id, { x, y: top + HEADING + i * ROW + BOX.height / 2 }));
  }
  const cardsWidth = best.count * CARD + (best.count - 1) * COLUMN_GAP;
  return { positions, frames, centres: sources.length ? [BOX.width / 2, left + cardsWidth / 2] : [cardsWidth / 2] };
}
