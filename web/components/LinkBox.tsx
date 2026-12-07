"use client";

import { useState } from "react";
import { api } from "@/lib/api";
import { Icon } from "@/components/Icon";

// A one-time link to set a password, for the owner (or the ZeeNote admin) to send: ZeeNote sends no email itself
export type MadeLink = { email: string; name: string; url: string; expires: string; new: boolean };

export async function makeLink(email: string, name: string): Promise<MadeLink> {
  const made = await api<{ token: string; expires_at: string; new: boolean }>("/links", { body: { email } });
  const expires = new Date(`${made.expires_at.replace(" ", "T")}Z`).toLocaleString("en-US", { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
  return { email, name, url: `${window.location.origin}/set-password?token=${made.token}`, expires, new: made.new };
}

export function LinkBox({ link, onClose }: { link: MadeLink; onClose: () => void }) {
  const [copied, setCopied] = useState<boolean | null>(null);

  async function copy() {
    try {
      await navigator.clipboard.writeText(link.url);
      setCopied(true);
    } catch {
      setCopied(false); // the link is selectable in the box
    }
  }

  return (
    <div className="link-box" role="status">
      <div className="row" style={{ justifyContent: "space-between", alignItems: "flex-start" }}>
        <p className="small">
          <b>{link.new ? `${link.name}'s link to set a password` : `${link.name}'s link to set a new password`}</b>
          <br />
          <span className="soft">
            Send it to {link.name} yourself, such as on Slack. It works once, until {link.expires}.
            {!link.new && " Their old password works until they use it."}
          </span>
        </p>
        <button type="button" className="btn ghost icon" onClick={onClose} aria-label="Close the link" title="Close">
          <Icon name="close" size={14} />
        </button>
      </div>
      <div className="row" style={{ gap: 8 }}>
        <input readOnly value={link.url} aria-label={`${link.name}'s link`} onFocus={(event) => event.target.select()} />
        <button type="button" className="btn" onClick={copy}>
          <Icon name={copied ? "check" : "copy"} size={14} /> {copied ? "Copied" : "Copy"}
        </button>
      </div>
      {copied === false && <span className="field-problem">This browser didn&apos;t allow copying. Select the link and copy it.</span>}
    </div>
  );
}
