# Security Policy

Open Agent Tag can connect to source code, chat history, observability systems, and internal documentation. Treat deployments as privileged automation.

## Reporting

Please report security issues privately to the repository owner. Do not open a public issue for vulnerabilities.

## Handling Secrets

- Store credentials in environment variables or a secret manager.
- Do not commit `.env`, tokens, private keys, Slack IDs from private workspaces, private repository URLs, customer data, or exported logs.
- Rotate any credential that was ever committed, even if it was later deleted.

## Deployment Notes

- Use least-privilege GitHub App permissions.
- Limit Slack scopes to the channels and APIs required.
- Scope Confluence, Figma, Grafana, Lucid, Jam.dev, and database credentials to the smallest useful surface.
- Keep coding workflows isolated in worktrees and review generated diffs before merging.

