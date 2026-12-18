// Lookups over the working, shared by the screens that show figures.

import { factValue, metricValue } from "./format";
import type { Fact, Metric, Working } from "./types";

export interface Indexed {
  facts: Map<string, Fact>;
  metrics: Map<string, Metric>;
}

const cache = new WeakMap<Working, Indexed>();

export function indexWorking(w: Working): Indexed {
  let found = cache.get(w);
  if (!found) {
    found = {
      facts: new Map(w.facts.map((f) => [f.key, f])),
      metrics: new Map(w.metrics.map((m) => [m.metric_id, m])),
    };
    cache.set(w, found);
  }
  return found;
}

/** A figure for a summary line: what it says, where it came from (F read, C calculated), and the item to open. */
export interface Figure {
  text: string;
  tag: "F" | "C";
  fact?: Fact;
  metric?: Metric;
}

export function fact(ix: Indexed, key: string): Figure | null {
  const f = ix.facts.get(key);
  if (!f) return null;
  return { text: factValue(f.value, f.unit, f.type), tag: "F", fact: f };
}

export function metric(ix: Indexed, id: string): Figure | null {
  const m = ix.metrics.get(id);
  if (!m || m.value === null) return null;
  return { text: metricValue(m.value, m.unit), tag: "C", metric: m };
}

/** The first metric that exists among several spellings (a template and a standard basis, say). */
export function firstMetric(ix: Indexed, ...ids: string[]): Figure | null {
  for (const id of ids) {
    const m = metric(ix, id);
    if (m) return m;
  }
  return null;
}
