// The scoring rules in force, fetched once per page load and shared by every
// score card (bands and the "Scoring rules" fold-out). Null until loaded or
// when the fetch fails; the cards then show the score steps without the rules.
import { useEffect, useState } from 'react';
import { getScoringRules } from '../../api';
import type { ScoringRules } from '../../scoring';

let cached: Promise<ScoringRules | null> | null = null;

export function refreshScoringRules(): void {
  cached = null;
}

export default function useScoringRules(): ScoringRules | null {
  const [rules, setRules] = useState<ScoringRules | null>(null);
  useEffect(() => {
    let live = true;
    cached ??= getScoringRules().then((r) => r.rules).catch(() => null);
    cached.then((r) => { if (live) setRules(r); });
    return () => { live = false; };
  }, []);
  return rules;
}
