import React, { memo, useState } from "react";

import { formatClock } from "../incidents";
import { axisMax, linePaths } from "../traffic";
import { Card } from "./ui/card";

const PLOT = { width: 600, height: 100 };
const SHARES = [0.05, 0.1, 0.25, 0.5, 1];
const RATES = [1, 2, 5, 10, 25, 50, 100, 250, 500];
// Checked for contrast and colour-blind separation on the card background.
const SERVER = { field: "serverErrors", label: "Server errors", color: "#ef4444" };
const CLIENT = { field: "clientErrors", label: "Client errors", color: "#3b82f6" };
const RATE = { field: "rate", label: "Requests per second", color: "#0d9488" };

const percent = (value) => `${(value * 100).toFixed(value > 0 && value < 0.1 ? 1 : 0)}%`;
const perSecond = (value) => value.toLocaleString([], { maximumFractionDigits: value < 10 ? 1 : 0 });

function Reading({ series, value }) {
  return (
    <span className="flex items-center gap-2">
      <span aria-hidden="true" className="h-0.5 w-4 rounded" style={{ backgroundColor: series.color }} />
      <span className="text-muted-foreground">{series.label}</span>
      <span className="font-medium tabular-nums">{value}</span>
    </span>
  );
}

function Plot({ windows, series, max, format, selected, onSelect }) {
  const first = windows[0].at;
  const span = windows[windows.length - 1].at - first || 1;
  const position = selected && `${((selected.at - first) / span) * 100}%`;
  const select = ({ clientX, currentTarget }) => {
    const { left, width } = currentTarget.getBoundingClientRect();
    const at = first + ((clientX - left) / width) * span;
    onSelect(windows.reduce((best, window) => (
      Math.abs(window.at - at) < Math.abs(best.at - at) ? window : best)));
  };
  return (
    <div className="flex gap-2">
      <div aria-hidden="true" className="flex h-24 w-10 flex-col justify-between text-right text-xs leading-none tabular-nums text-muted-foreground">
        <span>{format(max)}</span>
        <span>{format(0)}</span>
      </div>
      <div
        aria-hidden="true"
        className="relative h-24 min-w-0 flex-1 touch-pan-y"
        onPointerMove={select}
        onPointerDown={select}
        onPointerLeave={() => onSelect(null)}
      >
        <svg viewBox={`0 0 ${PLOT.width} ${PLOT.height}`} preserveAspectRatio="none" className="h-full w-full overflow-visible">
          {[0, 0.5, 1].map((at) => (
            <line key={at} x1="0" x2={PLOT.width} y1={at * PLOT.height} y2={at * PLOT.height}
              className="stroke-border" vectorEffect="non-scaling-stroke" />
          ))}
          {series.flatMap(({ field, color }) => linePaths(windows, field, max, PLOT).map((path, index) => (
            <path key={`${field}${index}`} d={path} fill="none" stroke={color} strokeWidth="2"
              strokeLinejoin="round" strokeLinecap="round" vectorEffect="non-scaling-stroke" />
          )))}
        </svg>
        {selected && (
          <>
            <span className="absolute inset-y-0 w-px bg-muted-foreground" style={{ left: position }} />
            {series.map(({ field, color }) => (
              <span key={field} className="absolute h-2 w-2 -translate-x-1/2 translate-y-1/2 rounded-full ring-2 ring-card"
                style={{ left: position, bottom: `${Math.min(1, selected[field] / max) * 100}%`, backgroundColor: color }} />
            ))}
          </>
        )}
      </div>
    </div>
  );
}

function WindowTable({ windows }) {
  const now = Date.now();
  return (
    <details className="mt-4 text-sm">
      <summary className="w-fit cursor-pointer rounded py-2 text-muted-foreground hover:text-foreground">
        Show as a table
      </summary>
      <div tabIndex={0} role="region" aria-label="Traffic windows" className="mt-2 max-h-64 overflow-auto rounded border border-border">
        <table className="w-full text-right tabular-nums">
          <thead className="sticky top-0 bg-card text-xs text-muted-foreground">
            <tr>
              <th scope="col" className="p-2 text-left font-medium">Window ended</th>
              {[SERVER, CLIENT, RATE].map(({ field, label }) => (
                <th key={field} scope="col" className="p-2 font-medium">{label}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {[...windows].reverse().map((window) => (
              <tr key={window.id} className="border-t border-border">
                <th scope="row" className="p-2 text-left font-normal">{formatClock(window.at, now)}</th>
                <td className="p-2">{percent(window.serverErrors)}</td>
                <td className="p-2">{percent(window.clientErrors)}</td>
                <td className="p-2">{perSecond(window.rate)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </details>
  );
}

function TrafficCard({ windows }) {
  const [selectedId, setSelectedId] = useState(null);
  const selected = windows.find(({ id }) => id === selectedId);
  const shown = selected ?? windows[windows.length - 1];
  const select = (window) => setSelectedId(window?.id ?? null);
  const peak = (field) => Math.max(...windows.map((window) => window[field]));

  return (
    <Card className="p-4 sm:p-6">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 className="font-semibold">Recent traffic</h2>
        {shown && (
          <p className="text-sm tabular-nums text-muted-foreground">
            {selected ? "At" : "Latest window,"} {formatClock(shown.at, Date.now())}
          </p>
        )}
      </div>
      {windows.length < 2 ? (
        <p className="py-8 text-center text-sm text-muted-foreground">
          The chart starts after two windows of traffic.
        </p>
      ) : (
        <>
          <h3 className="mt-4 text-sm text-muted-foreground">Share of requests that failed</h3>
          <div className="mb-3 mt-1 flex flex-wrap gap-x-6 gap-y-1 text-sm">
            <Reading series={SERVER} value={percent(shown.serverErrors)} />
            <Reading series={CLIENT} value={percent(shown.clientErrors)} />
          </div>
          <Plot windows={windows} series={[CLIENT, SERVER]} selected={selected} onSelect={select} format={percent}
            max={axisMax(Math.max(peak("serverErrors"), peak("clientErrors")), SHARES)} />
          <div className="mb-3 mt-6 text-sm">
            <Reading series={RATE} value={perSecond(shown.rate)} />
          </div>
          <Plot windows={windows} series={[RATE]} selected={selected} onSelect={select} format={perSecond}
            max={axisMax(peak("rate"), RATES)} />
          <div aria-hidden="true" className="ml-12 mt-2 flex justify-between text-xs tabular-nums text-muted-foreground">
            <span>{formatClock(windows[0].at, Date.now())}</span>
            <span>{formatClock(windows[windows.length - 1].at, Date.now())}</span>
          </div>
          <WindowTable windows={windows} />
        </>
      )}
    </Card>
  );
}

export default memo(TrafficCard);
