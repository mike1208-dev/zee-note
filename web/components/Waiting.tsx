"use client";

import { useEffect, useState } from "react";
import { Spinner } from "@/components/Spinner";

// The seconds since the component showed up
function useSeconds() {
  const [seconds, setSeconds] = useState(0);
  useEffect(() => {
    const timer = setInterval(() => setSeconds((count) => count + 1), 1000);
    return () => clearInterval(timer);
  }, []);
  return seconds;
}

// While the AI works, which takes about 15–30 seconds: what it does and the time so far, so it's clear nothing is stuck
// onStop: a Stop button, so a slow AI never holds the page
export function Waiting({ title, doing, onStop }: { title: string; doing: string; onStop?: () => void }) {
  const seconds = useSeconds();
  return (
    <div className="empty">
      <Spinner />
      <b>{title}</b>
      <span className="small">{doing}</span>
      {/* a screen reader isn't told every second, only when it's slower than usual */}
      <span className="small faint" aria-hidden="true">This usually takes 15–30 seconds · {seconds} s</span>
      {seconds >= 45 && <span className="small">Still working. The AI is slower than usual right now.</span>}
      {onStop && (
        <button type="button" className="btn sm" onClick={onStop} style={{ marginTop: 8 }}>
          Stop
        </button>
      )}
    </div>
  );
}

// The short form, in a line above a card's buttons, for a shorter wait such as Check again
export function WaitingLine({ title, usually }: { title: string; usually: string }) {
  const seconds = useSeconds();
  return (
    <div className="waiting-line">
      <span className="spinner sm" aria-hidden="true" />
      <span>{title}</span>
      <span className="faint" aria-hidden="true">This usually takes {usually} · {seconds} s</span>
    </div>
  );
}
