---
name: agent-trajectory
description: Turn an agent session log (Claude Code, Codex, or any JSONL transcript) into a self-contained HTML trajectory viewer — per-turn ledger of every tool call, context-usage curve, and an optional "learn" tier where the agent annotates each step with goals, whys, and a per-turn storyline for people studying how agents work.
---

# Agent Trajectory

Visualize what an agent actually did, turn by turn: every tool call with its
arguments, result, duration and status, plus a context-usage curve. Two tiers:

- **raw** (default): pure log parsing, no model calls, instant.
- **learn**: raw + AI-written annotations — a one-line goal per turn, a short
  "why" under key tool calls, and a 3-sentence storyline per turn. For people
  learning how agents work under the hood.

Everything runs locally; the log never leaves the machine. Output is one
self-contained HTML file (no network, no dependencies).

## Steps

All bundled files live next to this SKILL.md — use absolute paths. `<skill-dir>`
below means this SKILL.md's directory. Work files go in a temp dir (`<tmp>`).

### 1. Parse the session log

```sh
python3 <skill-dir>/parse_trajectory.py -o <tmp>/trajectory.json
```

Discovery is automatic: it finds the newest session for the current working
directory across Claude Code (`~/.claude/projects`, override with
`$CLAUDE_CONFIG_DIR`) and Codex (`~/.codex/sessions`, override with
`$CODEX_HOME`). When run from inside a live session, the newest session is the
current one. Useful flags:

- `--list` — show candidate session logs instead of parsing.
- `--session <path>` — parse an explicit log file (any host; also via
  `$AGENT_TRAJECTORY_SESSION`). If the user pointed at a specific session or a
  different host's file, use this.
- `--host claude|codex` — pin the adapter.

If discovery fails (unsupported host), fall back: locate the host's transcript
yourself if you know where it is and pass `--session`; if there is no parseable
log at all, tell the user which hosts are supported instead of fabricating data.

### 2. Decide the tier

Default is **raw**. Use **learn** when the user asks for the teaching /
annotated / explained version (e.g. "教学档", "learn mode", "explain each
step"). If the user explicitly asked for this skill with no tier hint and the
session is small (< ~40 tool calls), prefer learn — it is the differentiating
tier — and say so; otherwise raw.

### 3. (learn tier only) Write annotations

Read `<tmp>/trajectory.json` and write `<tmp>/annotations.json`:

```json
{
  "lang": "<language of the conversation>",
  "turns": [
    {
      "index": 1,
      "goal": "one sentence: what this turn set out to do",
      "story": "2–4 sentences retelling what actually happened, including failures and pivots",
      "whys": { "<event id>": "one sentence: why the agent took this step" }
    }
  ]
}
```

Rules — these keep annotations honest:

- Ground every sentence in the parsed events (tool names, args, results,
  errors, user_note corrections). Never invent steps that are not in the JSON.
- Write in the conversation's language.
- `whys` are sparse: pick the 5–10 pivotal calls per turn (first probe of a new
  direction, a failure, the fix, the verification) — not every call. Key them
  by the event `id` field (e.g. `"t2e15"`).
- Failures and dead ends are the most instructive parts; never smooth them
  over in `story`.
- A turn with no tool calls still gets `goal` and `story` (no `whys`).

### 4. Render

```sh
# raw tier:
python3 <skill-dir>/render.py --data <tmp>/trajectory.json -o ./agent-trajectory-<yyyymmdd-HHMM>.html
# learn tier:
python3 <skill-dir>/render.py --data <tmp>/trajectory.json --annotations <tmp>/annotations.json -o ./agent-trajectory-<yyyymmdd-HHMM>.html
```

Write the output into the current working directory (or where the user asked).

### 5. Present it

- If the host can render or attach files in its own UI (e.g. Claude Code
  desktop renders HTML inline), send the file that way — that is the native
  experience.
- Otherwise open it in the default browser (`open <file>` on macOS,
  `xdg-open` on Linux) or, if headless, print the absolute path.
- Mention the built-in toggles: click a tool row for full arguments/result;
  the Annotations checkbox switches learn ↔ raw view in place.

## Normalized JSON (adapter contract)

`parse_trajectory.py` emits `agent-trajectory/v1`; to support another host,
produce this shape and pass it to `render.py` (or add an adapter function to
the parser and send a PR):

```
{ schema, host, session: {id, path, cwd, title},
  context_window: int|null,
  turns: [ { index, user_text, started, ended, subagent_events,
             events: [ { id, kind: tool|assistant|thinking|user_note|context|system|compaction,
                         ts, tool?, args?, result?, status?, duration_ms?,
                         text?, context_tokens? } ],
             stats: {events, tool_calls, errors, duration_ms, context_end} } ] }
```

## Notes

- Long content is clipped in the report (the full text stays in the original
  log); the clip marker looks like `…[+N chars]`.
- The context curve reads per-request token usage (input + cache) — it is the
  model's actual context footprint, including compaction drops.
- Subagent (sidechain) traffic is tallied per turn, not expanded, to keep the
  report readable.
