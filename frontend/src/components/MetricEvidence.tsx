import { useState } from "react";
import type { Evidence } from "../api/types";

const COLLAPSED_COUNT = 6;

export function MetricEvidence({ items }: { items: Evidence[] }) {
  const [expanded, setExpanded] = useState(false);
  const visible = expanded ? items : items.slice(0, COLLAPSED_COUNT);
  const hidden = items.length - visible.length;
  return <>
    <ul className="evidence-list">{visible.map((item) => <li key={item.id}>
      <strong>{item.metric}: {String(item.value)}</strong>
      {item.label && <span>{item.label}</span>}
      <small>{item.source} · {item.period}</small>
    </li>)}</ul>
    {items.length > COLLAPSED_COUNT && <button type="button" className="button-secondary evidence-toggle" aria-expanded={expanded} onClick={() => setExpanded(!expanded)}>
      {expanded ? "Show fewer" : `Show all ${items.length} (${hidden} more)`}
    </button>}
  </>;
}
