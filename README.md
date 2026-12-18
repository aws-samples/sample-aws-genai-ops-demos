# AWS GenAI for Operations Demos

This repository contains deployable code samples demonstrating how generative AI drives operational excellence across security, cost optimization, resilience, and automation. Each demo provides working implementations that solve real operational challenges - deploy as-is with one click, or adapt to your specific environment and business needs with minimal customization effort.

## Available Demos

### Demos built on AWS Ops Agent

These demos use AWS Ops Agent (formerly AWS DevOps Agent), its Agent Spaces, skills or MCP integration.

| Demo Name | Pillar | Description | Repository |
|-----------|--------|-------------|------------|
| AI-Powered Security Posture with Prowler + DevOps Agent | Security | Continuous Prowler scans with Nova-generated remediation playbooks and AWS DevOps Agent incident dispatch, surfaced in a React dashboard | [security/prowler-security-findings-agent/](security/prowler-security-findings-agent/README.md) |
| Intelligent EKS Incident Investigation with Amazon DevOps Agent | Observability | Automatically detect, investigate, and diagnose EKS infrastructure incidents using Amazon DevOps Agent — reducing mean time to resolution from hours to minutes | [observability/eks-investigation-devops-agent/](observability/eks-investigation-devops-agent/README.md) |
| Intelligent AWS Site-to-Site VPN Tunnel Investigation with Amazon DevOps Agent | Observability | Automatically detect, investigate, and diagnose Site-to-Site VPN tunnel failures with BGP routing using Amazon DevOps Agent — reducing mean time to resolution from hours to minutes | [observability/aws-site-to-site-vpn-tunnel-investigation-devops-agent/](observability/aws-site-to-site-vpn-tunnel-investigation-devops-agent/README.md) |
| Aurora MySQL Incident Investigation with Business Context (AWS DevOps Agent) | Observability | Start a connection storm on a business-tagged Aurora MySQL cluster, or change its tags, from a Demo Lab, and let AWS DevOps Agent with the aurora-incident-business-context skill add who is affected, the cost per minute, SLA timing and compliance exposure to its investigation | [observability/aurora-mysql-incident-investigation-devops-agent/](observability/aurora-mysql-incident-investigation-devops-agent/README.md) |
| SaaS Status MCP Server for AWS DevOps Agent | Observability | Remote MCP server on Bedrock AgentCore giving AWS DevOps Agent real-time visibility into upstream SaaS dependency health (Snowflake, Datadog, GitHub, and 25 more) — so investigations stop chasing internal infrastructure when the outage is upstream | [observability/saas-status-mcp/](observability/saas-status-mcp/README.md) |
| Proactive AWS Health Event Impact Analyzer | Observability | Use AWS DevOps Agent to triage AWS Health events, assess blast radius from application topology, and route multi-team notifications (email, Slack, MS Teams, Jira) automatically | [observability/proactive-health-event-impact-analyzer/](observability/proactive-health-event-impact-analyzer/README.md) |
| FSx for Windows SLA Review with AWS DevOps Agent | Resilience | Mis-configure an FSx for Windows file system on purpose (rotated AD credentials, backups off, no alarm) and let AWS DevOps Agent, with the FSx SLA optimizer skill, rate its availability posture and name the fix | [resilience/fsx-windows-sla-review-devops-agent/](resilience/fsx-windows-sla-review-devops-agent/README.md) |
| Resilience Review with AWS Ops Agent | Resilience | Open one resilience gap at a time in a small serverless orders API whose data and secret are already replicated to a second Region (point-in-time recovery off behind the replica, a Secrets Manager endpoint in one AZ, an instruction planted in a tag) and let AWS Ops Agent, with the resilience-review skill, say in Chat where the workload stands for each failure scenario and where to start | [resilience/resilience-review-devops-agent/](resilience/resilience-review-devops-agent/README.md) |
| Well-Architected Agent demo | Resilience | Deploy a deliberately flawed workload (single-Region, or active/active in two Regions with documented gaps) with a Well-Architected Agent profile configured to review it, and check its resilience, security, cost and performance recommendations against a known list | [resilience/well-architected-agent-demo/](resilience/well-architected-agent-demo/README.md) |

### Standalone demos

These demos run on their own and do not require AWS Ops Agent.

| Demo Name | Pillar | Description | Repository |
|-----------|--------|-------------|------------|
| AI Incident Response Playbook Builder | Security | Analyze AWS architecture and generate tailored IR playbooks with MITRE ATT&CK mapping, SSM Automation documents, and step-by-step response procedures | [security/ai-incident-response-playbook-builder/](security/ai-incident-response-playbook-builder/README.md) |
| AI Permission Boundary Generator | Security | Analyze CloudTrail logs for IAM roles/users, identify unused permissions, and generate least-privilege permission boundaries as ready-to-deploy CDK/CloudFormation resources | [security/ai-permission-boundary-generator/](security/ai-permission-boundary-generator/README.md) |
| IAM Security Assistant | Security | Conversational IAM security assistant that queries Security Hub findings, analyzes role usage via CloudTrail, generates least-privilege policies, and assesses blast radius — all read-only, with exportable remediation artifacts | [security/ai-iam-access-analyzer-assistant/](security/ai-iam-access-analyzer-assistant/README.md) |
| AI-Powered Graviton Migration Assessment | Cost Optimization | Get comprehensive migration assessment with cost analysis and ready-to-use migration artifacts for any codebase | [cost-optimization/ai-graviton-migration-assessment/](cost-optimization/ai-graviton-migration-assessment/README.md) |
| AWS GenAI Cost Optimization Kiro Power | Cost Optimization | MCP server for static code analysis of AWS GenAI service usage patterns with cost optimization recommendations and Kiro IDE integration | [cost-optimization/aws-genai-cost-optimization-mcp-server/](cost-optimization/aws-genai-cost-optimization-mcp-server/README.md) |
| AI Dataset Training Audit | Operations Automation | Pre-flight validation for LLM fine-tuning datasets: seven checks (schema, duplicates, PII via Comprehend, viability, cost) producing a GO/NO-GO/GO-WITH-FIXES verdict and 0–100 quality score before any GPU spend | [operations-automation/ai-dataset-training-audit/](operations-automation/ai-dataset-training-audit/README.md) |
| AI-Powered Technical Documentation Generation | Operations Automation | Generate comprehensive technical documentation with architecture analysis, API docs, and operational guides from any codebase | [operations-automation/ai-documentation-generation/](operations-automation/ai-documentation-generation/README.md) |
| AI-Powered Legacy System Automation | Operations Automation | Automate complex web workflows on legacy systems using cloud-based browser automation with session recording and live monitoring | [operations-automation/ai-legacy-system-browser-automation/](operations-automation/ai-legacy-system-browser-automation/README.md) |
| AI Password Reset Chatbot | Operations Automation | Conversational password reset with streaming responses, session persistence, and secure Cognito integration for anonymous access | [operations-automation/ai-password-reset-chatbot/](operations-automation/ai-password-reset-chatbot/README.md) |
| AWS Services Lifecycle Tracker (moved) | Operations Automation | Moved to [awslabs/support-solutions-aws](https://github.com/awslabs/support-solutions-aws/tree/main/Operations/service-lifecycle-tracker). Track AWS service deprecations and the account resources they affect with one Lambda durable function refresh pipeline, intelligent status categorization and an admin dashboard | [operations-automation/aws-services-lifecycle-tracker/](operations-automation/aws-services-lifecycle-tracker/README.md) |
| AWS Services Lifecycle Tracker V2 (work in progress) | Operations Automation | Next version of the lifecycle tracker, starting from the same code base. Under active development | [operations-automation/aws-services-lifecycle-tracker-v2/](operations-automation/aws-services-lifecycle-tracker-v2/README.md) |
| AI Lambda Runtime Migration Assistant | Operations Automation | Assess deprecated-runtime Lambda functions across an AWS Organization: org-wide multi-account discovery via Trusted Advisor, AI assessment with Amazon Nova, a durable 5-step Refresh pipeline and a React dashboard | [operations-automation/ai-lambda-runtime-migration/](operations-automation/ai-lambda-runtime-migration/README.md) |
| AnyCompany IT Demo Portal | Operations Automation | Multi-portal enterprise IT system simulation demonstrating AI-powered legacy system automation using Amazon Nova Act with the AgentCore Browser Tool | [operations-automation/anycompany-it-demo-portal/](operations-automation/anycompany-it-demo-portal/README.md) |
| AWS Feature Relevance Notification System | Observability | AI-powered scoring of AWS feature announcements against registered workload profiles using Bedrock, with Slack notifications for high-relevance updates | [observability/aws-feature-relevance-notification-system/](observability/aws-feature-relevance-notification-system/README.md) |
| Natural Language Chaos Engineering with AWS FIS | Resilience | Transform natural language descriptions into validated AWS FIS experiment templates with current capabilities and intelligent caching | [resilience/ai-chaos-engineering-with-fis/](resilience/ai-chaos-engineering-with-fis/README.md) |
| AI Load Test Generator Agent | Resilience | Turn an API spec (OpenAPI/Swagger or HAR) into a runnable load-test script with Amazon Bedrock AgentCore, and optionally launch it via AWS Distributed Load Testing | [resilience/ai-load-test-generation-with-dlt/](resilience/ai-load-test-generation-with-dlt/README.md) |
| EKS Self-Healing Agent (Agatha) | Resilience | In-cluster agent that detects CrashLoopBackOff pods on Amazon EKS, runs root cause analysis with Amazon Bedrock, and patches the Deployment memory limit after an operator approves the fix | [resilience/eks-self-healing-agent/](resilience/eks-self-healing-agent/README.md) |

## Repository Structure

```
cost-optimization/
├── ai-graviton-migration-assessment/
└── aws-genai-cost-optimization-mcp-server/
operations-automation/
├── ai-dataset-training-audit/
├── ai-documentation-generation/
├── ai-lambda-runtime-migration/
├── ai-legacy-system-browser-automation/
├── ai-password-reset-chatbot/
├── anycompany-it-demo-portal/
├── aws-services-lifecycle-tracker/
└── aws-services-lifecycle-tracker-v2/
observability/
├── aurora-mysql-incident-investigation-devops-agent/
├── aws-feature-relevance-notification-system/
├── aws-site-to-site-vpn-tunnel-investigation-devops-agent/
├── eks-investigation-devops-agent/
├── proactive-health-event-impact-analyzer/
└── saas-status-mcp/
resilience/
├── ai-chaos-engineering-with-fis/
├── ai-load-test-generation-with-dlt/
├── eks-self-healing-agent/
├── fsx-windows-sla-review-devops-agent/
├── resilience-review-devops-agent/
└── well-architected-agent-demo/
security/
├── ai-iam-access-analyzer-assistant/
├── ai-incident-response-playbook-builder/
├── ai-permission-boundary-generator/
└── prowler-security-findings-agent/
shared/
├── scripts/                # Common prerequisite checks
└── utils/                  # Shared region/account utilities
```

Each demo folder typically contains:
```
[demo-name]/
├── README.md              # Deployment guide
├── ARCHITECTURE.md        # Technical design
├── deploy-*.ps1           # PowerShell deployment script
├── deploy-*.sh            # Bash deployment script
└── [additional files]     # Demo-specific resources
```

## Getting Started

1. Browse the available demos in the table above
2. Click on the repository link for your chosen demo
3. Follow the demo's README.md for detailed deployment instructions
4. Deploy using the provided Infrastructure as Code scripts

## Prerequisites

- AWS CLI configured with appropriate permissions
- AWS CDK (TypeScript or Python) for infrastructure deployment
- Node.js 20+ (for CDK-based demos)
- Python 3.10+ (for Python-based demos)

## Technology Stack

### Core AI Services
- **Amazon Bedrock** - Foundation model access and management
- **Amazon Nova Models** - Latest generation AI models
- **Amazon Bedrock AgentCore** - Multi-step AI workflow orchestration
- **AWS Transform** - AI-powered code transformation and documentation generation

### Integration Frameworks
- **Model Context Protocol (MCP) Servers** - Standardized tool integration
- **Kiro** - AI-assisted development workflows

### Supporting Services
- **AWS Lambda** - Serverless compute
- **Amazon CloudWatch** - Monitoring and logging
- **AWS Systems Manager** - Configuration management
- **Amazon S3** - Object storage
- **Amazon DynamoDB** - NoSQL database

## Cost Considerations

Each demo includes detailed cost estimates and optimization recommendations. Typical costs range from $10-50/month depending on usage patterns. See individual demo READMEs for specific cost breakdowns.

## For Contributors

This repository includes AI-assisted development guidance via steering files in `.kiro/steering/`. These files provide project standards, patterns, and anti-patterns to any AI coding assistant.

| AI IDE | How to use the steering files |
|--------|-------------------------------|
| **Kiro** | Loads automatically from `.kiro/steering/` |
| **Cursor** | Reference `.kiro/steering/contributor-guide.md` in project context or `.cursorrules` |
| **GitHub Copilot** | Reference via `.github/copilot-instructions.md` |
| **Cline** | Reference via `.clinerules` |
| **Claude Code** | Reference via `CLAUDE.md` |
| **Other** | Point your AI assistant to `.kiro/steering/contributor-guide.md` |

Start with the [Contributor Guide](.kiro/steering/contributor-guide.md) for all project standards.

## Contributing

We welcome community contributions! Please see [CONTRIBUTING.md](CONTRIBUTING.md) for guidelines.

## Security

See [CONTRIBUTING](CONTRIBUTING.md#security-issue-notifications) for more information.

## License

This library is licensed under the MIT-0 License. See the [LICENSE](LICENSE) file.

## 👏 Contributors

Shout out to these awesome contributors:

<a href="https://github.com/aws-samples/sample-aws-genai-ops-demos/graphs/contributors">
  <img src="https://contrib.rocks/image?repo=aws-samples/sample-aws-genai-ops-demos" />
</a>

