// Shared pieces of the Scoring rules tab (Settings): an editable rules
// table whose cells refuse a value that would let a score pass 100, the Nova
// limit slider, and section headings. See pages/ScoringRulesTab.tsx.
import React from 'react';
import Table from '@cloudscape-design/components/table';
import Header from '@cloudscape-design/components/header';
import FormField from '@cloudscape-design/components/form-field';
import Input from '@cloudscape-design/components/input';
import Slider from '@cloudscape-design/components/slider';
import SpaceBetween from '@cloudscape-design/components/space-between';
import Box from '@cloudscape-design/components/box';
import Icon from '@cloudscape-design/components/icon';
import Badge from '@cloudscape-design/components/badge';

// One editable rule row: a label, an optional threshold and its points.
export type RuleRow<K extends string> = {
  id: string; group: string; rule: string;
  threshold?: { key: K; prefix?: string; suffix: string };
  points?: { key: K; signed?: boolean; suffix?: string };
  note?: string;
};

const signed = (n: number) => (n > 0 ? `+${n}` : n < 0 ? `−${-n}` : '+0');

function NumberCell({ value, setValue }: { value: number; setValue: (v: number) => void }) {
  return (
    <Input autoFocus type="number" inputMode="numeric" value={String(value)}
      onChange={({ detail }) => setValue(Number(detail.value) || 0)} />
  );
}

// An embedded Cloudscape table whose Threshold and Points cells edit in place.
export function RulesTable<K extends string>({ rows, values, set, pointsHeader = 'Points', errors = {}, check }: {
  rows: RuleRow<K>[]; values: Record<K, number>; set: (k: K, v: number) => void;
  pointsHeader?: string; errors?: Partial<Record<K, string>>;
  // Returns an error when the typed value would break the 100-point limit.
  // Cloudscape keeps the cell open and refuses the save while it returns one.
  check?: (k: K, v: number) => string | undefined;
}) {
  const validate = (key: K | undefined, value: unknown) =>
    key == null || value == null || value === '' ? undefined : check?.(key, Number(value));
  return (
    <Table
      variant="embedded"
      wrapLines
      items={rows}
      trackBy="id"
      ariaLabels={{
        activateEditLabel: (column, item) => `Edit ${item.rule} ${typeof column.header === 'string' ? column.header : ''}`,
        cancelEditLabel: () => 'Cancel',
        submitEditLabel: () => 'Save value',
        tableLabel: 'Scoring rules',
      }}
      submitEdit={(item, column, newValue) => {
        const target = column.id === 'threshold' ? item.threshold?.key : item.points?.key;
        if (target == null || newValue == null || newValue === '') return;
        // Second guard behind the cell validation: never store a refused value.
        if (check?.(target, Number(newValue))) throw new Error(check(target, Number(newValue)));
        set(target, Number(newValue));
      }}
      columnDefinitions={[
        { id: 'group', header: 'Step', width: 120, cell: (r) => <Badge color="grey">{r.group}</Badge> },
        { id: 'rule', header: 'Rule', cell: (r) => <SpaceBetween size="xxxs"><span>{r.rule}</span>{r.note && <Box variant="small" color="text-body-secondary">{r.note}</Box>}</SpaceBetween> },
        {
          id: 'threshold', header: 'When', width: 190,
          cell: (r) => r.threshold
            ? <Box>{r.threshold.prefix ? `${r.threshold.prefix} ` : ''}<b>{values[r.threshold.key]}</b> {r.threshold.suffix}</Box>
            : <Box color="text-body-secondary">—</Box>,
          editConfig: {
            ariaLabel: 'Threshold',
            editIconAriaLabel: 'editable',
            errorIconAriaLabel: 'Error',
            disabledReason: (r) => (r.threshold ? undefined : 'No threshold for this rule'),
            validation: (r, value) => validate(r.threshold?.key, value),
            editingCell: (r, { currentValue, setValue }) =>
              <NumberCell value={currentValue ?? (r.threshold ? values[r.threshold.key] : 0)} setValue={setValue} />,
          },
        },
        {
          id: 'points', header: pointsHeader, width: 120,
          cell: (r) => {
            if (!r.points) return <Box color="text-body-secondary">—</Box>;
            const v = values[r.points.key];
            const err = errors[r.points.key];
            return (
              <SpaceBetween size="xxxs">
                <Box textAlign="right" fontWeight="bold">{r.points.signed ? signed(v) : v}{r.points.suffix ?? ''}</Box>
                {err && <Box variant="small" color="text-status-error" textAlign="right">{err}</Box>}
              </SpaceBetween>
            );
          },
          editConfig: {
            ariaLabel: pointsHeader,
            editIconAriaLabel: 'editable',
            errorIconAriaLabel: 'Error',
            disabledReason: (r) => (r.points ? undefined : 'Nothing to edit'),
            validation: (r, value) => validate(r.points?.key, value),
            editingCell: (r, { currentValue, setValue }) =>
              <NumberCell value={currentValue ?? (r.points ? values[r.points.key] : 0)} setValue={setValue} />,
          },
        },
      ]}
    />
  );
}

// The slider stops at the points left: it cannot be dragged past the limit.
export function NovaLimit({ value, set, description, room }: {
  value: number; set: (v: number) => void; description: string; room: number;
}) {
  const most = value + Math.max(0, room);
  return (
    <FormField label={<>Nova adjustment, largest change <Icon name="gen-ai" size="small" ariaLabel="Generated by AI" /></>}
      description={`${description} 0 turns it off.`}
      constraintText={`Up to ±${Math.min(30, most)} with the points left.`}>
      <Slider value={value} min={0} max={30} step={5} tickMarks onChange={({ detail }) => set(Math.min(detail.value, most))}
        valueFormatter={(v) => `±${v}`} ariaDescription="Largest change Nova may make" />
    </FormField>
  );
}

export const Section = ({ title, description, children }: { title: string; description?: string; children: React.ReactNode }) => (
  <SpaceBetween size="s">
    <Header variant="h3" description={description}>{title}</Header>
    {children}
  </SpaceBetween>
);

