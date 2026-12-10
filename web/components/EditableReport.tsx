"use client";

import { useEffect, useRef } from "react";
import { htmlToMarkdown } from "@/lib/editing";

// The report as it looks in Slack, edited in place: each change goes back as Markdown (lib/editing.ts), which Copy for
// Slack, Save and Check again use. The page only draws the report again while it isn't being typed in, so the cursor
// never jumps. html is null while it's drawn from older text than what was typed, so the last words never vanish
export function EditableReport({ html, onChange, disabled }: { html: string | null; onChange: (markdown: string) => void; disabled: boolean }) {
  const box = useRef<HTMLDivElement>(null);
  const shown = useRef(""); // the HTML last put in the box

  useEffect(() => {
    const element = box.current;
    if (!element || html === null || html === shown.current || document.activeElement === element) return;
    element.innerHTML = html;
    shown.current = html;
  }, [html]);

  function changed() {
    if (box.current) onChange(htmlToMarkdown(box.current));
  }

  // once the person is done, the report is drawn from its Markdown again, so it looks as it will in Slack. If that
  // drawing isn't back yet, the effect above puts it in when it comes; if it fails, the typed text stays
  function left() {
    const element = box.current;
    if (element && html !== null && html !== shown.current) {
      element.innerHTML = html;
      shown.current = html;
    }
  }

  return (
    <div
      ref={box}
      className="preview editable"
      contentEditable={!disabled}
      suppressContentEditableWarning
      role="textbox"
      aria-multiline="true"
      aria-label="Daily report"
      onInput={changed}
      onBlur={left}
      // pasted text comes in plain, without another page's styles; the report's own format is kept
      onPaste={(event) => {
        event.preventDefault();
        document.execCommand("insertText", false, event.clipboardData.getData("text/plain"));
      }}
    />
  );
}
