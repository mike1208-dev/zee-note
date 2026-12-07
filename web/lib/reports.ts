// The first tasks of a report, as one line: "Booking list shows the wrong date · Send an email…"
export function tasksOf(text: string): string {
  const plain = (line: string) => line.replace(/\[([^\]]*)\]\([^)]*\)/g, "$1").replace(/[*_`#>]/g, "").replace(/^\s*[-•]\s*/, "").trim();
  const lines = text.split("\n");
  const nested = lines.filter((line) => /^\s{2,}[-•]/.test(line));
  const tasks = (nested.length ? nested : lines.filter((line) => /^[-•]\s/.test(line))).map(plain).filter(Boolean); // without icons, tasks aren't indented
  return (tasks.length ? tasks : [plain(text.replace(/\s+/g, " "))]).slice(0, 3).join(" · ");
}

// A day as the API writes it (2026-12-07), in this browser's own time zone
export function dayOf(date: Date): string {
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")}`;
}
