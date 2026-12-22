import React from "react";
import { AlertTriangle, CheckCircle2, CircleDashed, WifiOff } from "lucide-react";

import { formatAgo, formatClock, formatDuration } from "../incidents";
import { Card } from "./ui/card";

const TONES = {
  critical: { Icon: AlertTriangle, box: "border-red-500 bg-red-950", icon: "text-red-400" },
  warning: { Icon: WifiOff, box: "border-orange-500 bg-card", icon: "text-orange-400" },
  ok: { Icon: CheckCircle2, box: "border-green-600 bg-card", icon: "text-green-400" },
  neutral: { Icon: CircleDashed, box: "border-border bg-card", icon: "text-blue-400" },
};

export function StatusBanner({ summary, lastEnded, now }) {
  const { tone, headline, detail, incident } = summary;
  const { Icon, box, icon } = TONES[tone];
  return (
    <section aria-label="Current status" className={`flex gap-4 rounded-lg border p-4 sm:p-6 ${box}`}>
      <Icon aria-hidden="true" className={`mt-1 h-6 w-6 shrink-0 ${icon}`} />
      <div className="min-w-0">
        {/* Only the headline and its note are announced. The times change every second. */}
        <p role="status" className="text-xl font-semibold sm:text-2xl">{headline}</p>
        {incident && (
          <p className="mt-1 tabular-nums">
            Started {incident.startUnknown && "before "}{formatClock(incident.startMs, now)}, last seen{" "}
            {formatAgo(incident.lastMs, now)}
            {incident.service && `, in ${incident.service}`}
          </p>
        )}
        {/* Always rendered: a live region added together with its text is often not read out. */}
        <p role="status" className={detail ? "mt-1 text-sm text-muted-foreground" : "sr-only"}>{detail}</p>
        {tone === "ok" && lastEnded && (
          <p className="mt-1 text-sm tabular-nums text-muted-foreground">
            Last problem ended {formatAgo(lastEnded.lastMs, now)}.
          </p>
        )}
      </div>
    </section>
  );
}

const SOURCES = { model: null, "log-rule": "application logs", "business-rule": "a business metric" };

const origin = ({ source, service }) => [
  service && `Service ${service}`,
  source && SOURCES[source] !== null && `Reported by ${SOURCES[source] ?? source}`,
].filter(Boolean).join(" · ");

export function IncidentList({ incidents, active, historyStatus, now, onDismiss }) {
  const ended = incidents.filter((incident) => !active.includes(incident));
  const heading = React.useRef(null);
  return (
    <Card className="p-4 sm:p-6">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 ref={heading} tabIndex={-1} className="font-semibold">Incidents</h2>
        {ended.length > 0 && (
          // The button goes away once clicked, so keep focus in this card.
          <button type="button" onClick={() => { onDismiss(ended); heading.current.focus(); }}
            className="-mx-2 rounded px-2 py-2 text-sm text-muted-foreground hover:text-foreground">
            Dismiss ended
          </button>
        )}
      </div>
      {historyStatus === "unavailable" && (
        <p className="mt-2 text-sm text-orange-400">Earlier incidents could not be loaded.</p>
      )}
      {incidents.length === 0 ? (
        <p className="py-8 text-center text-sm text-muted-foreground">
          {historyStatus === "loading" ? "Loading incidents…" : "No incidents"}
        </p>
      ) : (
        <ul className="mt-4 divide-y divide-border border-t border-border">
          {incidents.map((incident) => {
            const isActive = active.includes(incident);
            return (
              <li key={incident.id} data-incident className="grid gap-x-4 gap-y-1 py-3 sm:grid-cols-[5rem_1fr_auto]">
                <span className={`text-sm font-medium ${isActive ? "text-red-400" : "text-muted-foreground"}`}>
                  {isActive ? "Active" : "Ended"}
                </span>
                <div className="min-w-0">
                  <p data-cause className="break-words">{incident.message}</p>
                  {origin(incident) && <p className="text-sm text-muted-foreground">{origin(incident)}</p>}
                </div>
                <div className="text-sm tabular-nums text-muted-foreground sm:text-right">
                  <p>{incident.startUnknown && "Before "}{formatClock(incident.startMs, now)}</p>
                  <p>
                    {incident.lastMs > incident.startMs
                      ? `${incident.startUnknown ? "Over " : "For "}${formatDuration(incident.lastMs - incident.startMs)}`
                      : "One alert"}
                    {incident.count > 1 && `, ${incident.count} alerts`}
                  </p>
                </div>
              </li>
            );
          })}
        </ul>
      )}
    </Card>
  );
}
