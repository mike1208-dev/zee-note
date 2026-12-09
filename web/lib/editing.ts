// The report edited in its preview, back to the report's Markdown (checker/markup.py turns it into HTML). Only what the
// report uses is kept: paragraphs, lists, bold, links and the section emoji. Anything else keeps its text

// as EMOJI in checker/markup.py, the other way
const CODES: Record<string, string> = { "📅": ":date:", "✅": ":white_check_mark:", "🎯": ":dart:", "🚧": ":construction:", "📝": ":memo:" };
const EMOJI = new RegExp(Object.keys(CODES).join("|"), "gu");

// A line's text, with bold as **…** and links as [text](address), or the address alone when it's the text
function inline(node: Node): string {
  if (node.nodeType === Node.TEXT_NODE) return (node.textContent ?? "").replace(/ /g, " ").replace(EMOJI, (emoji) => CODES[emoji]);
  if (!(node instanceof HTMLElement)) return "";
  const tag = node.tagName;
  if (tag === "BR" || tag === "UL" || tag === "OL") return ""; // a line break and the items inside are lines of their own
  const text = [...node.childNodes].map(inline).join("");
  if (tag === "A") {
    const href = node.getAttribute("href") ?? "";
    const words = node.textContent?.trim() ?? "";
    return !/^https?:\/\//.test(href) ? text : words === href || !words ? href : `[${words}](${href})`;
  }
  if ((tag === "STRONG" || tag === "B") && text.trim()) return `**${text.trim()}**`;
  return text;
}

// The lines of a paragraph or an item: a <br> or a block inside it, such as a <div> the browser adds on Enter, starts a new one
function lines(node: Node): string[] {
  const found = [""];
  for (const child of node.childNodes) {
    if (child instanceof HTMLElement && (child.tagName === "UL" || child.tagName === "OL")) continue;
    if (child instanceof HTMLElement && child.tagName === "BR") found.push("");
    else if (child instanceof HTMLElement && (child.tagName === "DIV" || child.tagName === "P")) found.push(...lines(child), "");
    else found[found.length - 1] += inline(child);
  }
  return found.map((line) => line.replace(/\s+/g, " ").trim()).filter(Boolean);
}

function list(element: HTMLElement, depth: number, out: string[]) {
  for (const item of element.children) {
    if (item.tagName === "UL" || item.tagName === "OL") {
      list(item as HTMLElement, depth + 1, out); // a list right inside a list, as some browsers make on Tab
      continue;
    }
    const [first = "", ...rest] = lines(item);
    out.push(`${"  ".repeat(depth)}- ${first}`, ...rest.map((line) => `${"  ".repeat(depth + 1)}${line}`));
    for (const inner of item.children) if (inner.tagName === "UL" || inner.tagName === "OL") list(inner as HTMLElement, depth + 1, out);
  }
}

export function htmlToMarkdown(root: HTMLElement): string {
  const out: string[] = [];
  for (const block of root.childNodes) {
    const element = block instanceof HTMLElement ? block : null;
    // an empty line before a part that had one (data-gap), and before one the person added
    if (out.length && (element?.hasAttribute("data-gap") || (element && !["UL", "OL"].includes(element.tagName)))) out.push("");
    if (element && (element.tagName === "UL" || element.tagName === "OL")) list(element, 0, out);
    else out.push(...lines(element ?? ({ childNodes: [block] } as unknown as Node)).map((line, i, all) => (i < all.length - 1 ? `${line}  ` : line)));
  }
  return out.join("\n").replace(/\n{3,}/g, "\n\n").trim();
}
