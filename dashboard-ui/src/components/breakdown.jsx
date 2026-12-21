import React from "react";

import { Card } from "./ui/card";

const number = (value) => value.toLocaleString();
const percent = (share) => (share > 0 && share < 0.01 ? "<1%" : `${Math.round(share * 100)}%`);

export default function Breakdown({ title, note, rows, empty, children }) {
  return (
    <Card className="p-4 sm:p-6">
      <h2 className="font-semibold">{title}</h2>
      <p className="mt-1 text-xs text-muted-foreground">{note}</p>
      {rows.length === 0 ? (
        <p className="py-6 text-center text-sm text-muted-foreground">{empty}</p>
      ) : (
        <ul className="mt-4 space-y-3 text-sm">
          {rows.map(({ label, hint, count, share, color = "bg-slate-500" }) => (
            <li key={label}>
              <div className="flex items-baseline justify-between gap-3">
                <span className="min-w-0 break-words">
                  {label}
                  {hint && <span className="ml-2 text-muted-foreground">{hint}</span>}
                </span>
                <span className="shrink-0 tabular-nums">
                  {number(count)} <span className="text-muted-foreground">{percent(share)}</span>
                </span>
              </div>
              <div aria-hidden="true" className="mt-1 h-1 rounded bg-muted">
                <div className={`h-1 rounded ${color}`} style={{ width: `${Math.min(1, share) * 100}%` }} />
              </div>
            </li>
          ))}
        </ul>
      )}
      {children}
    </Card>
  );
}
