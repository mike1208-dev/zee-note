"use client";

import { useEffect, useRef, useState } from "react";
import { htmlToMarkdown } from "@/lib/editing";

// The report as it looks in Slack, edited in place: each change goes back as Markdown (lib/editing.ts), which Copy for
// Slack, Save and Check again use. The page only draws the report again while it isn't being typed in, so the cursor
// never jumps. html is null while it's drawn from older text than what was typed, so the last words never vanish.
// Opened before its first drawing (after an edit in the Markdown tab), it waits for it and can't be typed in: an older
// drawing would turn back the Markdown edits at the first key. failed says that drawing didn't come
type Props = { html: string | null; onChange: (markdown: string) => void; disabled: boolean; failed: boolean; onRetry: () => void };

export function EditableReport({ html, onChange, disabled, failed, onRetry }: Props) {
  const box = useRef<HTMLDivElement>(null);
  const shown = useRef(""); // the HTML last put in the box
  const [drawn, setDrawn] = useState(false);

  useEffect(() => {
    const element = box.current;
    if (!element || html === null || html === shown.current || document.activeElement === element) return;
    element.innerHTML = html;
    shown.current = html;
    setDrawn(true);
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
    <>
      {!drawn &&
        (failed ? (
          <p className="error">
            The report couldn&apos;t be drawn. Edit it in the Markdown tab, or{" "}
            <button type="button" className="link" onClick={onRetry}>try again</button>.
          </p>
        ) : (
          <p className="faint" role="status">Drawing the report…</p>
        ))}
      <div
        ref={box}
        className="preview editable"
        hidden={!drawn}
        contentEditable={!disabled && drawn}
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
    </>
  );
}
