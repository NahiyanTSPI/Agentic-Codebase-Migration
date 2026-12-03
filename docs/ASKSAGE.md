# Running the agents through Ask Sage

Ask Sage provides an Anthropic-compatible endpoint that Claude Code can use,
and an OpenAI-compatible endpoint for Codex. **Confirm with your IT or Ask
Sage administrator** that this integration is approved for your account, and
which base URL your instance uses. The values below are from Ask Sage's
public documentation for the `chat.asksage.ai` instance.

## Claude Code via Ask Sage

Option 1, settings file (`~/.claude/settings.json`, your user settings, not
this repo's `.claude/settings.json`):

```json
{
  "env": {
    "ANTHROPIC_BASE_URL": "https://api.asksage.ai/server/anthropic",
    "ANTHROPIC_AUTH_TOKEN": "your-asksage-token-here",
    "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1"
  }
}
```

Option 2, environment variables for one terminal session:

```bash
export ANTHROPIC_BASE_URL="https://api.asksage.ai/server/anthropic"
export ANTHROPIC_AUTH_TOKEN="your-asksage-token-here"
export CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1
claude
```

Check inside Claude Code with `/status`: it should show the Ask Sage base URL.
Do not also set `ANTHROPIC_API_KEY`; if both are set, the API key can take
precedence. Pick the model with `/model` (Ask Sage lists the Claude models
available to your account).

The orchestrator (`tools/orchestrate.py`) calls `claude -p`, which inherits
these settings, so no code change is needed.

**Never put the token in this repo.** `.claude/settings.local.json` is
git-ignored if you prefer a project-local file.

## Codex via Ask Sage
Ask Sage documents a TOML-based Codex setup. Follow the "OpenAI Codex"
integration page in the Ask Sage docs, then run:

```bash
python tools/orchestrate.py convert HVLDL --agent codex
python tools/orchestrate.py qa DTCPAC --agent codex
```

Codex reads `AGENTS.md`. The `.claude/` hook does not run for Codex, so the
data guardrails rely on the instructions and Codex's sandbox.

## On CMS Databricks
The same repo runs on Databricks with two changes, both in `tools/spark_io.py`:
read tables with `spark.table(...)` instead of CSV, and write outputs with
`saveAsTable`. See `docs/BREAKDOWN.md`, "Moving to Databricks".

## Sources
- Ask Sage Claude Code integration: https://docs.asksage.ai/docs/v2/integrations/claude-code.html
- Ask Sage integrations overview: https://docs.asksage.ai/docs/v2/integrations/integrations.html
