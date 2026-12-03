"use client";

import { useEffect, useState } from "react";
import { Icon } from "@/components/Icon";

// bad: something went wrong, such as a report that wasn't saved
export type Toast = { text: string; bad?: boolean };

// A success goes away by itself. An error stays until it's closed, so it isn't missed
export function useToast(ms = 3000) {
  const [toast, setToast] = useState<Toast | null>(null);
  useEffect(() => {
    if (!toast || toast.bad) return;
    const timer = setTimeout(() => setToast(null), ms);
    return () => clearTimeout(timer);
  }, [toast, ms]);
  return [toast, setToast] as const;
}

// A short message at the bottom of the page. A screen reader reads an error at once, and a success when it's free
export function ToastMessage({ toast, onClose }: { toast: Toast | null; onClose: () => void }) {
  if (!toast) return null;
  return (
    <div className={`toast${toast.bad ? " bad" : ""}`} role={toast.bad ? "alert" : "status"}>
      <Icon name={toast.bad ? "alert" : "check"} size={15} />
      {toast.text}
      {toast.bad && (
        <button type="button" className="toast-close" onClick={onClose} aria-label="Close">
          <Icon name="close" size={14} />
        </button>
      )}
    </div>
  );
}
