// Settings > Scoring rules: edit the points behind the priority and complexity
// scores, with the 100-point guardrail in each rules container and a preview on
// the current inventory. Saved rules apply at the next Discover; the backend
// (backend/scoring_rules.py) validates them again before it stores them.
import { useCallback, useEffect, useMemo, useState } from 'react';
import Container from '@cloudscape-design/components/container';
import Header from '@cloudscape-design/components/header';
import SpaceBetween from '@cloudscape-design/components/space-between';
import ColumnLayout from '@cloudscape-design/components/column-layout';
import FormField from '@cloudscape-design/components/form-field';
import Slider from '@cloudscape-design/components/slider';
import Toggle from '@cloudscape-design/components/toggle';
import Form from '@cloudscape-design/components/form';
import Button from '@cloudscape-design/components/button';
import Alert from '@cloudscape-design/components/alert';
import Box from '@cloudscape-design/components/box';
import Grid from '@cloudscape-design/components/grid';
import Table from '@cloudscape-design/components/table';
import Pagination from '@cloudscape-design/components/pagination';
import Icon from '@cloudscape-design/components/icon';
import KeyValuePairs from '@cloudscape-design/components/key-value-pairs';
import StatusIndicator, { StatusIndicatorProps } from '@cloudscape-design/components/status-indicator';
import { getFunctions, getScoringRules, saveScoringRules, MigrationFunction } from '../api';
import { funcName } from '../console-links';
import {
  ScoringRules, PriorityRules, ComplexityRules, LIMIT, priorityBudget, complexityBudget, budgetTotal, overBudget,
  previewPriority, previewComplexity, priorityLabelFor, complexityLabelFor, BudgetPart,
} from '../scoring';
import { RulesTable, RuleRow, NovaLimit, Section } from '../components/scoring/RulesTable';
import BudgetMeter, { budgetCounter } from '../components/scoring/BudgetMeter';
import { refreshScoringRules } from '../components/scoring/useScoringRules';

type PNum = { [K in keyof PriorityRules]: PriorityRules[K] extends number ? K : never }[keyof PriorityRules];
type CNum = keyof ComplexityRules;

// ---------------------------------------------------------------------------
// Rows of the editable tables
// ---------------------------------------------------------------------------
const PRIORITY_ROWS: RuleRow<PNum>[] = [
  { id: 's1', group: 'Start', rule: 'Red: past the deadline', points: { key: 'startRed' } },
  { id: 's2', group: 'Start', rule: 'Yellow: deadline within 180 days', points: { key: 'startYellow' } },
  { id: 's3', group: 'Start', rule: 'Inactive: no calls in 14 days', note: 'Fixed. No other rule applies.', points: { key: 'startInactive' } },
  { id: 'd1', group: 'Deadline', rule: 'Red, days past the deadline', threshold: { key: 'redFarDays', suffix: 'days or more' }, points: { key: 'redFarPts', signed: true } },
  { id: 'd2', group: 'Deadline', rule: 'Red, any other days past', points: { key: 'redPastPts', signed: true } },
  { id: 'd3', group: 'Deadline', rule: 'Yellow, days left', threshold: { key: 'yellowNearDays', suffix: 'days or less' }, points: { key: 'yellowNearPts', signed: true } },
  { id: 'd4', group: 'Deadline', rule: 'Yellow, days left', threshold: { key: 'yellowSoonDays', suffix: 'days or less' }, points: { key: 'yellowSoonPts', signed: true } },
  { id: 'u1', group: 'Usage', rule: 'Calls a day, 14-day average', threshold: { key: 'usageHighCalls', suffix: 'or more' }, points: { key: 'usageHighPts', signed: true } },
  { id: 'u2', group: 'Usage', rule: 'Calls a day, 14-day average', threshold: { key: 'usageMidCalls', suffix: 'or more' }, points: { key: 'usageMidPts', signed: true } },
  { id: 'u3', group: 'Usage', rule: 'Calls a day, 14-day average', threshold: { key: 'usageLowCalls', prefix: 'under', suffix: '' }, points: { key: 'usageLowPts', signed: true } },
];
const SECURITY_ROWS: RuleRow<PNum>[] = [
  { id: 'c', group: 'Security', rule: 'Critical CVE', points: { key: 'secCritical', signed: true } },
  { id: 'h', group: 'Security', rule: 'High CVE', points: { key: 'secHigh', signed: true } },
  { id: 'm', group: 'Security', rule: 'Moderate CVE', points: { key: 'secModerate', signed: true } },
  { id: 'l', group: 'Security', rule: 'Low CVE', points: { key: 'secLow', signed: true } },
];
const PRIORITY_LEVELS: RuleRow<PNum>[] = [
  { id: 'c', group: 'Level', rule: 'Critical', points: { key: 'bandCritical' } },
  { id: 'h', group: 'Level', rule: 'High', points: { key: 'bandHigh' } },
  { id: 'm', group: 'Level', rule: 'Medium', points: { key: 'bandMedium' } },
  { id: 'l', group: 'Level', rule: 'Low', note: 'Below Low: Inactive.', points: { key: 'bandLow' } },
];
const COMPLEXITY_ROWS: RuleRow<CNum>[] = [
  { id: 'b', group: 'Found', rule: 'Breaking change, each', threshold: { key: 'breakingCap', prefix: 'at most', suffix: 'pts' }, points: { key: 'breakingEach', signed: true } },
  { id: 'd', group: 'Found', rule: 'Deprecated API, each', threshold: { key: 'deprecatedCap', prefix: 'at most', suffix: 'pts' }, points: { key: 'deprecatedEach', signed: true } },
  { id: 'p', group: 'Found', rule: 'Dependency issue, each', threshold: { key: 'depsCap', prefix: 'at most', suffix: 'pts' }, points: { key: 'depsEach', signed: true } },
  { id: 's1', group: 'Code size', rule: 'Lines of code', threshold: { key: 'sizeMidLines', suffix: 'or more' }, points: { key: 'sizeMidPts', signed: true } },
  { id: 's2', group: 'Code size', rule: 'Lines of code', threshold: { key: 'sizeBigLines', suffix: 'or more' }, points: { key: 'sizeBigPts', signed: true } },
  { id: 'r', group: 'Code size', rule: 'Partial read: source cut to fit', points: { key: 'partialPts', signed: true } },
];
const COMPLEXITY_LEVELS: RuleRow<CNum>[] = [
  { id: 'h', group: 'Level', rule: 'High', points: { key: 'bandHigh' } },
  { id: 'm', group: 'Level', rule: 'Medium', note: 'Below Medium: Low.', points: { key: 'bandMedium' } },
];

// Error for a typed value that would let a score pass 100 (or a level outside 0-100).
// Thresholds (days, calls, lines) are counts, not points.
const COUNT_KEYS = new Set(['redFarDays', 'yellowNearDays', 'yellowSoonDays', 'usageHighCalls', 'usageMidCalls',
  'usageLowCalls', 'sizeMidLines', 'sizeBigLines']);
// Complexity "each" points and the cap ("at most") of the same list.
const EACH_CAP: Record<string, string> = { breakingEach: 'breakingCap', deprecatedEach: 'deprecatedCap', depsEach: 'depsCap' };
const CAP_EACH: Record<string, string> = Object.fromEntries(Object.entries(EACH_CAP).map(([e, c]) => [c, e]));

function limitError<R extends object>(rules: R, key: keyof R, value: number,
  budget: (r: R) => BudgetPart[], isLevel: boolean): string | undefined {
  const k = String(key);
  const r = rules as unknown as Record<string, number>;
  if (!Number.isInteger(value)) return 'Use a whole number.';
  if (isLevel) return value < 0 || value > LIMIT ? 'Use a score from 0 to 100.' : undefined;
  if (COUNT_KEYS.has(k)) return value < 0 ? 'Use 0 or more.' : undefined;
  // No single rule can be worth more than a whole score.
  if (value > LIMIT || value < -LIMIT) return `Use a number from −${LIMIT} to ${LIMIT}.`;
  if (EACH_CAP[k] && value > r[EACH_CAP[k]]) return `Use ${r[EACH_CAP[k]]} or less: one item cannot add more than the list's cap.`;
  if (CAP_EACH[k] && value < r[CAP_EACH[k]]) return `Use ${r[CAP_EACH[k]]} or more: the cap cannot be lower than one item.`;
  const next = budgetTotal(budget({ ...rules, [key]: value }));
  if (next <= LIMIT) return undefined;
  return `This makes the highest score ${next}. Use ${value - (next - LIMIT)} or less.`;
}

// ---------------------------------------------------------------------------
// Rules containers
// ---------------------------------------------------------------------------
function PriorityRulesForm({ p, set }: { p: PriorityRules; set: (k: keyof PriorityRules, v: number | boolean) => void }) {
  const values = p as unknown as Record<PNum, number>;
  const parts = priorityBudget(p);
  const check = (k: PNum, v: number) => limitError(p, k, v, priorityBudget, k.startsWith('band'));
  const room = LIMIT - budgetTotal(parts);
  const inactiveWouldPass = !p.secInactive && budgetTotal(priorityBudget({ ...p, secInactive: true })) > LIMIT;
  const errors: Partial<Record<PNum, string>> = {
    bandHigh: p.bandHigh >= p.bandCritical ? 'Lower than Critical' : undefined,
    bandMedium: p.bandMedium >= p.bandHigh ? 'Lower than High' : undefined,
    bandLow: p.bandLow >= p.bandMedium ? 'Lower than Medium' : undefined,
  };
  return (
    <Container header={<Header variant="h2" counter={budgetCounter(parts)}
      description="Rules set a base score from 0 to 100. Nova then moves it a little. Security adds a bonus. Click a value to change it.">Priority rules</Header>}>
      <SpaceBetween size="xl">
        <BudgetMeter parts={parts} />
        <Section title="Base score">
          <RulesTable rows={PRIORITY_ROWS} values={values} set={set} check={check} />
        </Section>
        <Section title="Nova">
          <NovaLimit value={p.novaLimit} room={room} set={(v) => set('novaLimit', v)} description="How far Nova may move the score, from tags and the function name." />
        </Section>
        <Section title="Security bonus" description="Added for the worst known vulnerability (OSV.dev). Bonuses do not add up.">
          <RulesTable rows={SECURITY_ROWS} values={values} set={set} pointsHeader="Bonus" check={check} />
          <ColumnLayout columns={2}>
            <FormField label="Share kept when only in a dev or test file" description="50% gives half the bonus.">
              <Slider value={p.secDevPercent} min={0} max={100} step={25} tickMarks
                onChange={({ detail }) => set('secDevPercent', detail.value)} valueFormatter={(v) => `${v}%`} />
            </FormField>
            <FormField label="Inactive functions" description="Off: an inactive function gets no bonus."
              errorText={inactiveWouldPass ? 'Turning this on would let a score pass 100.' : undefined}>
              <Toggle checked={p.secInactive} disabled={inactiveWouldPass}
                onChange={({ detail }) => set('secInactive', detail.checked)}>Give the bonus to inactive functions</Toggle>
            </FormField>
          </ColumnLayout>
        </Section>
        <Section title="Levels" description="Lowest score for each level.">
          <RulesTable rows={PRIORITY_LEVELS} values={values} set={set} pointsHeader="From score" errors={errors} check={check} />
        </Section>
      </SpaceBetween>
    </Container>
  );
}

function ComplexityRulesForm({ c, set }: { c: ComplexityRules; set: (k: keyof ComplexityRules, v: number) => void }) {
  const values = c as unknown as Record<CNum, number>;
  const parts = complexityBudget(c);
  const check = (k: CNum, v: number) => limitError(c, k, v, complexityBudget, k.startsWith('band'));
  const room = LIMIT - budgetTotal(parts);
  const errors: Partial<Record<CNum, string>> = { bandMedium: c.bandMedium >= c.bandHigh ? 'Lower than High' : undefined };
  return (
    <Container header={<Header variant="h2" counter={budgetCounter(parts)}
      description="Rules count what Nova found in the code. Nova then moves the score a little. Click a value to change it.">Complexity rules</Header>}>
      <SpaceBetween size="xl">
        <BudgetMeter parts={parts} />
        <Section title="Base score">
          <RulesTable rows={COMPLEXITY_ROWS} values={values} set={set} check={check} />
        </Section>
        <Section title="Nova">
          <NovaLimit value={c.novaLimit} room={room} set={(v) => set('novaLimit', v)} description="How far Nova may move the score, for what the counts miss." />
        </Section>
        <Section title="Levels" description="Lowest score for each level.">
          <RulesTable rows={COMPLEXITY_LEVELS} values={values} set={set} pointsHeader="From score" errors={errors} check={check} />
        </Section>
      </SpaceBetween>
    </Container>
  );
}

// ---------------------------------------------------------------------------
// Preview on the current inventory
// ---------------------------------------------------------------------------
const P_TYPE: Record<string, StatusIndicatorProps.Type> = { CRITICAL: 'error', HIGH: 'warning', MEDIUM: 'warning', LOW: 'info', INACTIVE: 'pending' };
const C_TYPE: Record<string, StatusIndicatorProps.Type> = { LOW: 'success', MEDIUM: 'warning', HIGH: 'error' };
const title = (s: string) => (s ? s.charAt(0) + s.slice(1).toLowerCase() : '—');

type PreviewRow = { name: string; pOld: string; pNew: string; pScore: number; cOld: string; cNew: string; cScore: number };

const Change = ({ from, to, types }: { from: string; to: string; types: Record<string, StatusIndicatorProps.Type> }) =>
  from === to
    ? <StatusIndicator type={types[to] || 'pending'}>{title(to)}</StatusIndicator>
    : (
      <SpaceBetween direction="horizontal" size="xxs" alignItems="center">
        <Box color="text-body-secondary"><s>{title(from)}</s></Box>
        <Icon name="arrow-right" size="small" />
        <StatusIndicator type={types[to] || 'pending'}>{title(to)}</StatusIndicator>
      </SpaceBetween>
    );

function Preview({ rules, functions, loading, edited }: { rules: ScoringRules; functions: MigrationFunction[]; loading: boolean; edited: boolean }) {
  const [onlyChanges, setOnlyChanges] = useState(true);
  const [page, setPage] = useState(1);
  const rows: PreviewRow[] = useMemo(() => functions
    .filter((f) => !f.resolved_at && f.migration_status !== 'SKIPPED' && f.priority_label)
    .map((f) => {
      const ps = previewPriority(f, rules.priority);
      const cs = previewComplexity(f, rules.complexity);
      return {
        name: funcName(f.function_arn), pOld: (f.priority_label || '').toUpperCase(), pNew: priorityLabelFor(ps, rules.priority), pScore: ps,
        cOld: (f.migration_complexity || '').toUpperCase(), cNew: f.migration_complexity ? complexityLabelFor(cs, rules.complexity) : '', cScore: cs,
      };
    }), [rules, functions]);
  const pChanged = rows.filter((r) => r.pOld !== r.pNew).length;
  const cChanged = rows.filter((r) => r.cOld !== r.cNew).length;
  const shown = (onlyChanges ? rows.filter((r) => r.pOld !== r.pNew || r.cOld !== r.cNew) : rows).slice().sort((a, b) => b.pScore - a.pScore);
  const PAGE = 10;
  const pages = Math.max(1, Math.ceil(shown.length / PAGE));
  const current = Math.min(page, pages);
  return (
    <Container header={<Header variant="h2" description={`What would change in the functions table if you saved the rules on the left. Uses your ${rows.length} active functions and Nova's last answers.`}>Preview</Header>}>
      <SpaceBetween size="l">
        <KeyValuePairs columns={2} items={[
          { label: 'Functions that change priority level', value: <Box fontSize="heading-xl" fontWeight="bold">{pChanged}</Box> },
          { label: 'Functions that change complexity level', value: <Box fontSize="heading-xl" fontWeight="bold">{cChanged}</Box> },
        ]} />
        {!loading && pChanged === 0 && cChanged === 0 && (
          <StatusIndicator type="info">
            {edited ? 'Your edits move no function to another level.' : 'No rule changed yet. Edit a value on the left to see what it changes here.'}
          </StatusIndicator>
        )}
        <Toggle checked={onlyChanges} onChange={({ detail }) => { setOnlyChanges(detail.checked); setPage(1); }}>Show only functions that change</Toggle>
        <Table
          variant="embedded"
          loading={loading}
          loadingText="Loading functions"
          items={shown.slice((current - 1) * PAGE, current * PAGE)}
          trackBy="name"
          wrapLines
          empty={<Box textAlign="center" color="text-body-secondary">No function changes level</Box>}
          columnDefinitions={[
            { id: 'name', header: 'Function', cell: (r) => r.name },
            { id: 'p', header: 'Priority', cell: (r) => <SpaceBetween size="xxxs"><Change from={r.pOld} to={r.pNew} types={P_TYPE} /><Box variant="small" color="text-body-secondary">{r.pScore}</Box></SpaceBetween> },
            { id: 'c', header: 'Complexity', cell: (r) => r.cNew ? <SpaceBetween size="xxxs"><Change from={r.cOld} to={r.cNew} types={C_TYPE} /><Box variant="small" color="text-body-secondary">{r.cScore}</Box></SpaceBetween> : <Box color="text-body-secondary">Not assessed</Box> },
          ]}
          pagination={<Pagination currentPageIndex={current} pagesCount={pages} onChange={({ detail }) => setPage(detail.currentPageIndex)} />}
        />
      </SpaceBetween>
    </Container>
  );
}

// ---------------------------------------------------------------------------
// Tab
// ---------------------------------------------------------------------------
export default function ScoringRulesTab() {
  const [rules, setRules] = useState<ScoringRules | null>(null);
  const [saved, setSaved] = useState<ScoringRules | null>(null);
  const [defaults, setDefaults] = useState<ScoringRules | null>(null);
  const [functions, setFunctions] = useState<MigrationFunction[]>([]);
  const [loadingFns, setLoadingFns] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [saveErrors, setSaveErrors] = useState<string[]>([]);
  const [justSaved, setJustSaved] = useState(false);

  const load = useCallback(async () => {
    setLoadError(null);
    try {
      const r = await getScoringRules();
      setRules(r.rules); setSaved(r.rules); setDefaults(r.defaults);
    } catch (e) {
      setLoadError(e instanceof Error ? e.message : 'Could not load the scoring rules');
    }
    try {
      setFunctions((await getFunctions()).functions);
    } finally {
      setLoadingFns(false);
    }
  }, []);
  useEffect(() => { load(); }, [load]);

  if (loadError) {
    return (
      <Container>
        <SpaceBetween size="s">
          <StatusIndicator type="error">{loadError}</StatusIndicator>
          <Button iconName="refresh" onClick={load}>Retry</Button>
        </SpaceBetween>
      </Container>
    );
  }
  if (!rules || !saved || !defaults) {
    return <Container><StatusIndicator type="loading">Loading scoring rules</StatusIndicator></Container>;
  }

  const same = (a: ScoringRules, b: ScoringRules) => JSON.stringify(a) === JSON.stringify(b);
  const dirty = !same(rules, saved);
  const over = overBudget(rules);
  const setP = (k: keyof PriorityRules, v: number | boolean) => { setJustSaved(false); setRules({ ...rules, priority: { ...rules.priority, [k]: v } }); };
  const setC = (k: keyof ComplexityRules, v: number) => { setJustSaved(false); setRules({ ...rules, complexity: { ...rules.complexity, [k]: v } }); };

  const save = async () => {
    setSaving(true); setSaveErrors([]);
    try {
      const out = await saveScoringRules(rules);
      if (out.saved && out.rules) { setRules(out.rules); setSaved(out.rules); setJustSaved(true); refreshScoringRules(); }
      else setSaveErrors(out.errors?.length ? out.errors : ['The rules were not saved.']);
    } catch (e) {
      setSaveErrors([e instanceof Error ? e.message : 'The rules were not saved.']);
    } finally {
      setSaving(false);
    }
  };

  return (
    <Form
      actions={
        <SpaceBetween direction="horizontal" size="xs" alignItems="center">
          {justSaved && <StatusIndicator type="success">Rules saved. They apply at the next Discover.</StatusIndicator>}
          <Button disabled={same(rules, defaults)} onClick={() => { setJustSaved(false); setRules(defaults); }}>Reset to defaults</Button>
          <Button disabled={!dirty} onClick={() => setRules(saved)}>Cancel</Button>
          <Button variant="primary" loading={saving} disabled={!dirty || over}
            disabledReason={over ? 'A rule set can pass 100. Lower some points first.' : undefined}
            onClick={save}>Save rules</Button>
        </SpaceBetween>
      }
    >
      <SpaceBetween size="l">
        <Alert type="info">Saved rules apply at the next Discover. Nova keeps its own small change, inside the limit set here.</Alert>
        {saveErrors.length > 0 && (
          <Alert type="error" header="The rules were not saved" dismissible onDismiss={() => setSaveErrors([])}>
            <ul>{saveErrors.map((e) => <li key={e}>{e}</li>)}</ul>
          </Alert>
        )}
        <Grid gridDefinition={[{ colspan: { default: 12, m: 7 } }, { colspan: { default: 12, m: 5 } }]}>
          <SpaceBetween size="l">
            <PriorityRulesForm p={rules.priority} set={setP} />
            <ComplexityRulesForm c={rules.complexity} set={setC} />
          </SpaceBetween>
          {/* Sticky: the preview stays in view while the rules on the left scroll.
              Its own scroll keeps a long preview inside the window. */}
          <div style={{ position: 'sticky', top: 16, maxHeight: 'calc(100vh - 32px)', overflowY: 'auto' }}>
            <Preview rules={rules} functions={functions} loading={loadingFns} edited={dirty} />
          </div>
        </Grid>
      </SpaceBetween>
    </Form>
  );
}
