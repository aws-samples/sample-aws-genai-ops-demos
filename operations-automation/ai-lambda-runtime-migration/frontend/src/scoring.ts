// Scoring rules (Settings > Scoring rules): types, the 100-point guardrail and
// a preview scorer. The backend is the source of truth (backend/scoring_rules.py
// validates and stores; discover.py, security.py and complexity.py score); this
// file mirrors the same rules so the Settings page can give feedback while the
// user types and preview the effect on the current inventory.
import type { MigrationFunction } from './api';

export type PriorityRules = {
  startRed: number; startYellow: number; startInactive: number;
  redFarDays: number; redFarPts: number; redPastPts: number;
  yellowNearDays: number; yellowNearPts: number; yellowSoonDays: number; yellowSoonPts: number;
  usageHighCalls: number; usageHighPts: number; usageMidCalls: number; usageMidPts: number; usageLowCalls: number; usageLowPts: number;
  novaLimit: number;
  secCritical: number; secHigh: number; secModerate: number; secLow: number; secDevPercent: number; secInactive: boolean;
  bandCritical: number; bandHigh: number; bandMedium: number; bandLow: number;
};
export type ComplexityRules = {
  breakingEach: number; breakingCap: number; deprecatedEach: number; deprecatedCap: number; depsEach: number; depsCap: number;
  sizeMidLines: number; sizeMidPts: number; sizeBigLines: number; sizeBigPts: number; partialPts: number;
  novaLimit: number; bandHigh: number; bandMedium: number;
};
export type ScoringRules = { priority: PriorityRules; complexity: ComplexityRules };

export const LIMIT = 100;
export const NOVA_MAX = 30;

// ---------------------------------------------------------------------------
// Guardrail: the highest score a rule set can give, part by part.
// ---------------------------------------------------------------------------
export type BudgetPart = { part: string; most: number };
const pos = (...n: number[]) => Math.max(0, ...n);

export function priorityBudget(p: PriorityRules): BudgetPart[] {
  // Two paths can give the top score: an active function, or an inactive one
  // (start + Nova, + security when allowed). The higher path counts.
  const active = pos(p.startRed + pos(p.redFarPts, p.redPastPts), p.startYellow + pos(p.yellowNearPts, p.yellowSoonPts));
  const usage = pos(p.usageHighPts, p.usageMidPts, p.usageLowPts);
  const security = pos(p.secCritical, p.secHigh, p.secModerate, p.secLow);
  const activeTotal = active + usage + p.novaLimit + security;
  const inactiveTotal = p.startInactive + p.novaLimit + (p.secInactive ? security : 0);
  if (inactiveTotal > activeTotal) {
    return [
      { part: 'Inactive start', most: p.startInactive },
      { part: 'Nova', most: p.novaLimit },
      { part: 'Security', most: p.secInactive ? security : 0 },
    ];
  }
  return [
    { part: 'Start + deadline', most: active },
    { part: 'Usage', most: usage },
    { part: 'Nova', most: p.novaLimit },
    { part: 'Security', most: security },
  ];
}

export function complexityBudget(c: ComplexityRules): BudgetPart[] {
  return [
    { part: 'Breaking changes', most: pos(c.breakingCap) },
    { part: 'Deprecated APIs', most: pos(c.deprecatedCap) },
    { part: 'Dependency issues', most: pos(c.depsCap) },
    { part: 'Code size', most: pos(c.sizeMidPts, c.sizeBigPts) },
    { part: 'Partial read', most: pos(c.partialPts) },
    { part: 'Nova', most: c.novaLimit },
  ];
}

export const budgetTotal = (parts: BudgetPart[]) => parts.reduce((s, x) => s + x.most, 0);
export const overBudget = (r: ScoringRules) =>
  budgetTotal(priorityBudget(r.priority)) > LIMIT || budgetTotal(complexityBudget(r.complexity)) > LIMIT;

// ---------------------------------------------------------------------------
// Preview scorer (same rules as the backend)
// ---------------------------------------------------------------------------
const clamp = (n: number, lo = 0, hi = 100) => Math.max(lo, Math.min(hi, n));
const n = (v: unknown) => Number(v ?? 0) || 0;

export function previewPriority(f: MigrationFunction, p: PriorityRules): number {
  const daily = n(f.avg_daily_invokes);
  const inactive = n(f.invocation_count_14d) === 0 && daily === 0;
  const days = n(f.days_to_deprecation);
  let base: number;
  if (inactive) base = p.startInactive;
  else {
    const red = String(f.alert_status || '').toLowerCase() === 'red';
    base = red ? p.startRed : p.startYellow;
    if (red) base += days <= -p.redFarDays ? p.redFarPts : days < 0 ? p.redPastPts : 0;
    else base += days <= p.yellowNearDays ? p.yellowNearPts : days <= p.yellowSoonDays ? p.yellowSoonPts : 0;
    base += daily >= p.usageHighCalls ? p.usageHighPts : daily >= p.usageMidCalls ? p.usageMidPts : daily < p.usageLowCalls ? p.usageLowPts : 0;
  }
  const withNova = clamp(clamp(base) + clamp(n(f.priority_adjustment), -p.novaLimit, p.novaLimit));
  const bySev: Record<string, number> = { CRITICAL: p.secCritical, HIGH: p.secHigh, MODERATE: p.secModerate, LOW: p.secLow, UNKNOWN: 0 };
  let bonus = 0;
  if (!inactive || p.secInactive) {
    for (const v of f.vulnerabilities || []) {
      const raw = bySev[v.severity] ?? 0;
      bonus = Math.max(bonus, v.dev ? Math.floor((raw * p.secDevPercent) / 100) : raw);
    }
  }
  return clamp(withNova + bonus);
}

export const priorityLabelFor = (s: number, p: PriorityRules) =>
  s >= p.bandCritical ? 'CRITICAL' : s >= p.bandHigh ? 'HIGH' : s >= p.bandMedium ? 'MEDIUM' : s >= p.bandLow ? 'LOW' : 'INACTIVE';

export function previewComplexity(f: MigrationFunction, c: ComplexityRules): number {
  const lines = n(f.lines_of_code);
  const base = Math.min((f.breaking_changes?.length ?? 0) * c.breakingEach, c.breakingCap)
    + Math.min((f.deprecated_apis?.length ?? 0) * c.deprecatedEach, c.deprecatedCap)
    + Math.min((f.dependency_issues?.length ?? 0) * c.depsEach, c.depsCap)
    + (lines >= c.sizeBigLines ? c.sizeBigPts : lines >= c.sizeMidLines ? c.sizeMidPts : 0)
    + (f.source_truncated ? c.partialPts : 0);
  return clamp(clamp(base) + clamp(n(f.complexity_adjustment), -c.novaLimit, c.novaLimit));
}

export const complexityLabelFor = (s: number, c: ComplexityRules) =>
  (s >= c.bandHigh ? 'HIGH' : s >= c.bandMedium ? 'MEDIUM' : 'LOW');
