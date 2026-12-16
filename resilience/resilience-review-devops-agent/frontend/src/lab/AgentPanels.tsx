import Markdown, { type Components } from 'react-markdown'
import remarkGfm from 'remark-gfm'
import Alert from '@cloudscape-design/components/alert'
import Badge, { BadgeProps } from '@cloudscape-design/components/badge'
import * as tokens from '@cloudscape-design/design-tokens'
import Box from '@cloudscape-design/components/box'
import Button from '@cloudscape-design/components/button'
import Container from '@cloudscape-design/components/container'
import CopyToClipboard from '@cloudscape-design/components/copy-to-clipboard'
import ExpandableSection from '@cloudscape-design/components/expandable-section'
import Header from '@cloudscape-design/components/header'
import KeyValuePairs from '@cloudscape-design/components/key-value-pairs'
import Link from '@cloudscape-design/components/link'
import SpaceBetween from '@cloudscape-design/components/space-between'
import StatusIndicator, { StatusIndicatorProps } from '@cloudscape-design/components/status-indicator'
import Table from '@cloudscape-design/components/table'
import TextContent from '@cloudscape-design/components/text-content'
import { AgentTask, Skill, UsageResponse, consoleLinks } from './api'

// The agent's summaries are Markdown written as standalone documents (they open with
// an H1). Inside a card, demote headings two levels and let TextContent set the
// typography, so the summary reads as one block instead of a page-sized headline.
const SUMMARY_COMPONENTS: Components = {
  h1: ({ children }) => <h3>{children}</h3>,
  h2: ({ children }) => <h4>{children}</h4>,
  h3: ({ children }) => <h5>{children}</h5>,
  h4: ({ children }) => <h5>{children}</h5>,
  a: ({ href, children }) => <Link external href={href}>{children}</Link>,
}

export function AgentMarkdown({ children }: { children: string }) {
  return (
    <TextContent>
      <Markdown remarkPlugins={[remarkGfm]} components={SUMMARY_COMPONENTS}>{children}</Markdown>
    </TextContent>
  )
}

// ---------------------------------------------------------------------------
// Skill: its registration state in the Agent Space (registered by the deploy script)
// ---------------------------------------------------------------------------

const AGENT_TOOLS_REPO = 'https://github.com/aws/tools-for-devops-agent'

/** Inline skill: the presenter creates it in the operator app by copy-paste (name, description, instructions). */
function InlineSkillFields({ skill }: { skill: Skill }) {
  return (
    <>
      <KeyValuePairs
        columns={1}
        items={[
          { label: 'Name', value: <CopyToClipboard variant="inline" textToCopy={skill.name} copyButtonAriaLabel="Copy skill name" copySuccessText="Name copied" copyErrorText="Copy failed" /> },
        ]}
      />
      <KeyValuePairs
        columns={1}
        items={[
          {
            label: 'Description',
            value: (
              <SpaceBetween size="xs">
                <Box variant="p">{skill.description}</Box>
                <CopyToClipboard variant="button" textToCopy={skill.description ?? ''} copyButtonText="Copy description" copySuccessText="Description copied" copyErrorText="Copy failed" />
              </SpaceBetween>
            ),
          },
        ]}
      />
      <ExpandableSection headerText="Instructions" headerActions={
        <CopyToClipboard variant="button" textToCopy={skill.instructions ?? ''} copyButtonText="Copy instructions" copySuccessText="Instructions copied" copyErrorText="Copy failed" />
      }>
        <Box variant="code">
          <pre style={{ whiteSpace: 'pre-wrap', margin: 0, fontSize: '0.85em' }}>{skill.instructions}</pre>
        </Box>
      </ExpandableSection>
    </>
  )
}

/**
 * Referenced skill that the deploy did NOT register: the one command that fetches, packages
 * and registers it (deploy-skill with the Agent Space id, its region and the agent types), and
 * the console upload as a fallback.
 */
function AgentToolsInstallFields({ skill }: { skill: Skill }) {
  // Built by the Lab API from the ref, agent types, Agent Space id and region deploy-all uses
  // (never from skill.ref, the tested commit: deploy-skill clones a branch or tag only).
  const cmd = skill.registerCommand
  if (!cmd) {
    return <Box color="text-body-secondary">Run the deploy script again: it registers the skill in this Agent Space.</Box>
  }
  const command = cmd.powershell
  const commandSh = cmd.bash
  return (
    <KeyValuePairs
      columns={1}
      items={[
        {
          label: 'Register it (run from the demo folder; the deploy script does this on its own)',
          value: (
            <SpaceBetween size="xs">
              <Box variant="code">{command}</Box>
              <SpaceBetween direction="horizontal" size="xs">
                <CopyToClipboard variant="button" textToCopy={command} copyButtonText="Copy PowerShell" copySuccessText="Copied" copyErrorText="Copy failed" />
                <CopyToClipboard variant="button" textToCopy={commandSh} copyButtonText="Copy Bash" copySuccessText="Copied" copyErrorText="Copy failed" />
              </SpaceBetween>
              <Box color="text-body-secondary" fontSize="body-s">
                Fetches the skill from {cmd.ref}, packages it and registers it in this Agent Space through the Asset API. Fallback: upload the zip it produces in the operator app (Knowledge, Skills). The skill stays in its repository; the demo references it.
              </Box>
            </SpaceBetween>
          ),
        },
      ]}
    />
  )
}

const REGISTRATION_STATUS: Record<string, StatusIndicatorProps.Type> = { ACTIVE: 'success', INACTIVE: 'stopped' }

/**
 * What the demo showcases, as its STATE in the Agent Space (read live through the Asset API),
 * not as installation instructions: the deploy registers the skill, so a registered skill is
 * the normal case and needs nothing from the presenter. When it is missing, the panel turns
 * into the prerequisite (rendered at the top of the page by LabPage) and shows the fix.
 */
export function SkillPanel({ skill, links }: { skill: Skill; links: ReturnType<typeof consoleLinks> }) {
  const referenced = skill.source === 'agent-tools'
  const reg = skill.registration
  const found = reg?.found === true
  const unknown = !reg || !reg.success
  const ref = skill.ref ?? 'main'
  const deployRef = skill.deployRef ?? 'main'
  // The link opens the tested commit; the deploy registers from a branch. Say both when they differ.
  const provenance = referenced && ref !== deployRef
    ? `Registered from ${deployRef}, tested at ${/^[0-9a-f]{40}$/.test(ref) ? ref.slice(0, 7) : ref}`
    : null
  const sourceUrl = referenced
    ? `${AGENT_TOOLS_REPO}/tree/${ref}/${skill.kind === 'custom-agent' ? 'custom-agents' : 'skills'}/${skill.name}`
    : undefined
  const skillUrl = found && reg?.assetId ? links.skill(reg.assetId) : null
  // Read and not found: LabPage moves this panel to the top of the page, as the prerequisite of
  // every scenario card, so it carries a warning rather than reading like the registered panel.
  const missing = !found && !unknown

  const registration = found
    ? <StatusIndicator type={REGISTRATION_STATUS[reg?.status ?? ''] ?? 'info'}>{reg?.status === 'ACTIVE' ? 'Registered, active' : `Registered, ${(reg?.status ?? '').toLowerCase()}`}</StatusIndicator>
    : unknown
      ? <StatusIndicator type="warning">Unknown{reg?.message ? `: ${reg.message}` : ''}</StatusIndicator>
      : <StatusIndicator type="error">Not registered in this Agent Space</StatusIndicator>

  return (
    <Container
      header={
        <Header
          variant="h2"
          description={found
            ? (referenced
              ? 'Skills teach the agent a domain. This one comes from the public Agent Tools repository; the deploy registered it, the demo never copies it.'
              : "Skills encode your team's reporting standards. They load automatically and change how the agent reasons and reports.")
            : 'The scenarios on this page demonstrate this skill. Until it is registered in the Agent Space, the agent answers without it.'}
          actions={
            <SpaceBetween direction="horizontal" size="xs">
              {skillUrl
                ? <Button href={skillUrl} iconAlign="right" iconName="external" target="_blank">Open the skill in the operator app</Button>
                : links.skills && <Button href={links.skills} iconAlign="right" iconName="external" target="_blank">Open Skills in the operator app</Button>}
            </SpaceBetween>
          }
        >
          {found ? 'Agent skill' : 'Agent skill: prerequisite'}
        </Header>
      }
    >
      <SpaceBetween size="l">
        {missing && (
          <Alert type="warning" header={`${skill.name} is not registered in this Agent Space`}>
            The agent answers every scenario without it, so the reviews on this page show nothing of the skill. Register it with the deploy script or the command in this panel, then refresh.
          </Alert>
        )}
        <KeyValuePairs
          columns={4}
          items={[
            {
              label: 'Skill',
              value: (
                <SpaceBetween size="xxxs">
                  {sourceUrl ? <Link external href={sourceUrl}>{skill.name}</Link> : skill.name}
                  {provenance && <Box color="text-body-secondary" fontSize="body-s">{provenance}</Box>}
                </SpaceBetween>
              ),
            },
            { label: 'Registration', value: registration },
            ...(found ? [{ label: 'Version', value: `${reg?.version ?? '?'}${reg?.updatedAt ? `, ${new Date(reg.updatedAt).toLocaleString()}` : ''}` }] : []),
            { label: 'Agent types', value: found && reg?.agentTypes?.length ? reg.agentTypes.join(', ') : (skill.agentType ?? 'Not registered') },
          ]}
        />
        <Box variant="p">{skill.pitch}</Box>
        {skill.feature && (
          <Box color="text-body-secondary" fontSize="body-s">Showcases: <strong>{skill.feature}</strong></Box>
        )}
        {referenced
          ? (missing && <AgentToolsInstallFields skill={skill} />)
          : (found
            ? <ExpandableSection headerText="Skill definition (already registered)"><SpaceBetween size="l"><InlineSkillFields skill={skill} /></SpaceBetween></ExpandableSection>
            : <InlineSkillFields skill={skill} />)}
      </SpaceBetween>
    </Container>
  )
}

// ---------------------------------------------------------------------------
// Agent tasks: what the agent did in the Agent Space, with execution facts
// ---------------------------------------------------------------------------

// Two badges, two jobs. The type badge names a category with no order and no status meaning, so it
// uses Cloudscape's categorical data-visualization palette, in palette order (design tokens, so dark
// mode follows). The priority badge carries the urgency in the severity colours; red belongs there only.
const TASK_TYPE_COLOR: Record<string, string> = {
  INVESTIGATION: tokens.colorChartsPaletteCategorical1,
  EVALUATION: tokens.colorChartsPaletteCategorical2,
  SYSTEM_LEARNING: tokens.colorChartsPaletteCategorical3,
  CHAT: tokens.colorChartsPaletteCategorical4,
  ON_DEMAND: tokens.colorChartsPaletteCategorical4,
}
// Badge's color prop only knows the status and severity palettes (and style is not in this
// components version), so the categorical badge is drawn with Cloudscape's own badge tokens.
function TypeBadge({ taskType }: { taskType: string }) {
  const background = TASK_TYPE_COLOR[taskType] ?? tokens.colorChartsPaletteCategorical5
  return (
    // Same metrics as Badge's own stylesheet: body-s font, body-m line height, 0 / space-xs padding.
    <span style={{
      display: 'inline-block', background, color: tokens.colorTextBadgeBlue,
      borderRadius: tokens.borderRadiusBadge, fontSize: tokens.fontSizeBodyS, lineHeight: tokens.lineHeightBodyM,
      padding: `0 ${tokens.spaceScaledXs}`, whiteSpace: 'nowrap',
    }}>
      {taskType.replace(/_/g, ' ')}
    </span>
  )
}
const PRIORITY_COLOR: Record<string, BadgeProps['color']> = {
  CRITICAL: 'severity-critical', HIGH: 'severity-high', MEDIUM: 'severity-medium', LOW: 'severity-low',
}

const TASK_STATUS: Record<string, StatusIndicatorProps.Type> = {
  COMPLETED: 'success', IN_PROGRESS: 'in-progress', FAILED: 'error', PENDING: 'pending',
}

function duration(log: AgentTask): string {
  const start = new Date(log.createdAt).getTime()
  const end = new Date(log.updatedAt || log.createdAt).getTime()
  const s = Math.max(0, Math.round((end - start) / 1000))
  return s >= 60 ? `${Math.floor(s / 60)}m ${s % 60}s` : `${s}s`
}

export function TasksPanel({ tasks, links, loading }: { tasks: AgentTask[]; links: ReturnType<typeof consoleLinks>; loading: boolean }) {
  return (
    <Table
      variant="container"
      loading={loading}
      loadingText="Loading agent tasks"
      items={tasks}
      trackBy="taskId"
      header={
        <Header
          variant="h2"
          counter={`(${tasks.length})`}
          // Chats are per-user executions, not backlog tasks: the Lab cannot list them, the operator app does.
          description="What AWS Ops Agent has done in this Agent Space, from its backlog: investigations, evaluations and system learning. Chats are per user and live in the operator app."
          actions={links.chat && <Button href={links.chat} iconAlign="right" iconName="external" target="_blank">Your chats in the operator app</Button>}
        >
          Agent tasks
        </Header>
      }
      empty={<Box textAlign="center" color="inherit">No tasks yet. This demo runs in Chat: the reviews are in your chats in the operator app, not in this backlog.</Box>}
      columnDefinitions={[
        { id: 'status', header: 'Status', cell: l => <StatusIndicator type={TASK_STATUS[l.status] ?? 'info'}>{l.status}</StatusIndicator> },
        {
          id: 'title', header: 'Task', cell: l => {
            // The operator-app path is documented for investigations only; other task types are not linked.
            const href = l.taskType === 'INVESTIGATION' ? links.investigation(l.taskId) : undefined
            return href ? <Link external href={href}>{l.title || l.taskId}</Link> : (l.title || l.taskId)
          },
        },
        { id: 'type', header: 'Type', cell: l => <SpaceBetween direction="horizontal" size="xxs"><TypeBadge taskType={l.taskType} />{l.priority && <Badge color={PRIORITY_COLOR[l.priority] ?? 'severity-neutral'}>{l.priority}</Badge>}</SpaceBetween> },
        { id: 'created', header: 'Created', cell: l => new Date(l.createdAt).toLocaleString() },
        { id: 'duration', header: 'Duration', cell: duration },
        { id: 'tools', header: 'Tool calls', cell: l => l.toolCalls ?? '–' },
        { id: 'skills', header: 'Skills loaded', cell: l => l.skillNames && l.skillNames.length > 0 ? l.skillNames.join(', ') : <Box color="text-status-inactive">none</Box> },
      ]}
      footer={tasks.some(l => l.summaryMd) && (
        <ExpandableSection headerText="Task summaries">
          <SpaceBetween size="m">
            {tasks.filter(l => l.summaryMd).map(l => (
              <ExpandableSection key={l.taskId} headerText={l.title || l.taskId} variant="footer">
                <AgentMarkdown>{l.summaryMd!}</AgentMarkdown>
              </ExpandableSection>
            ))}
          </SpaceBetween>
        </ExpandableSection>
      )}
    />
  )
}

// ---------------------------------------------------------------------------
// Spend: what the agent cost this month, by kind of work. Quotas are ignored
// (the usage API reports limit -1 when none is set; nobody presents on quotas).
// ---------------------------------------------------------------------------

const AGENT_SECOND_PRICE_USD = 0.0083

function spendLine(hours: number): string {
  const seconds = Math.round(hours * 3600)
  return `$${(seconds * AGENT_SECOND_PRICE_USD).toFixed(2)} (${seconds} agent-seconds at $${AGENT_SECOND_PRICE_USD}/s, list price)`
}

export function UsagePanel({ usage }: { usage: UsageResponse }) {
  const motions = [
    { label: 'Investigation', hours: usage.monthlyAccountInvestigationHours?.usage },
    { label: 'Evaluation', hours: usage.monthlyAccountEvaluationHours?.usage },
    { label: 'On-demand (chat)', hours: usage.monthlyAccountOnDemandHours?.usage },
    { label: 'System learning', hours: usage.monthlyAccountSystemLearningHours?.usage },
  ].filter((m): m is { label: string; hours: number } => typeof m.hours === 'number')
  const totalHours = motions.reduce((acc, m) => acc + m.hours, 0)
  return (
    <Container header={<Header variant="h2">Agent spend</Header>}>
      <KeyValuePairs
        columns={1}
        items={[
          { label: 'Estimated spend this month', value: <Box variant="strong">{spendLine(totalHours)}</Box> },
          ...motions.map(m => ({ label: m.label, value: spendLine(m.hours) })),
        ]}
      />
    </Container>
  )
}
