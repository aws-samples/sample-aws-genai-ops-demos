// The 100-point guardrail meter shown at the top of each rules container, so
// every edit gets feedback right where it was made.
import ProgressBar from '@cloudscape-design/components/progress-bar';
import StatusIndicator from '@cloudscape-design/components/status-indicator';
import SpaceBetween from '@cloudscape-design/components/space-between';
import { BudgetPart, budgetTotal, LIMIT } from '../../scoring';

export const budgetCounter = (parts: BudgetPart[]) => `(${budgetTotal(parts)} / ${LIMIT})`;

export default function BudgetMeter({ parts }: { parts: BudgetPart[] }) {
  const sum = budgetTotal(parts);
  const over = sum > LIMIT;
  return (
    <SpaceBetween size="xxs">
      <ProgressBar
        value={Math.min(sum, LIMIT)}
        label="Highest possible score with the current settings"
        description={`If every rule below hits at once: ${parts.map((x) => `${x.part} ${x.most}`).join(' + ')}`}
        status={over ? 'error' : 'in-progress'}
        resultText={`${sum} of ${LIMIT}`}
        additionalInfo={over ? undefined : sum === LIMIT ? 'Uses the full 100.' : `${LIMIT - sum} points left.`}
      />
      {over && <StatusIndicator type="error">Take off {sum - LIMIT} points. Rules that can pass 100 cannot be saved.</StatusIndicator>}
    </SpaceBetween>
  );
}
