# The agent plugin

This plugin hands action items to an AI agent. It is off by default, in
which case nothing of it shows up in monoqueue, or runs. To enable it, add
this to `~/.config/monoqueue/settings.conf`:

```ini
[plugins]
enable = agent
```

Command                      | Key in `mq ui`   | Description
-----------------------------|------------------|------------
`mq agent triage <url>...`   | `T`              | Estimate items' size and next action.
`mq agent work <url>`        | `A` (or `Shift+A`) | Work on an item interactively.
`mq agent promote <url>`     | `I`              | Create a GitHub issue for an item, and link the item into it.
`mq agent tune <url>`        | `R`              | Adjust the rules, starting from a misprioritized item.

`work` and `tune` take `--edit`, to edit the agent's prompt first, as
`Shift+A` and `R` do.

## What they do

Triage asks an agent ([Claude Code](https://claude.com/claude-code), by
default) to summarize an item, estimate its size (XS to XL), and name its
next action and who must take it: you, an agent, or others, on whom you
are then waiting. The agent may look closer at the item (e.g. read an
issue's comments) but not change anything. Results are kept in the item's
metadata, for rules such as:

```ini
quick-win = meta/triage/size in ("XS", "S")  -> +5: quick win
waiting   = meta/triage/actor == "others"    -> /4: waiting on others
```

Any other tool can triage items too, such as an agent you are already
talking to, by writing the same annotation, whose fields are `summary`,
`size`, `next_action`, and `actor` (`me`, `agent`, or `others`):

```shell
mq ls --json --limit 10 --where 'not meta/triage'
mq annotate <url> triage '{"size": "S", "actor": "me", "next_action": "...", "summary": "..."}'
```

Working on an item with an agent opens an interactive agent session about
it, in a new tmux window (when in tmux), within the local clone of the
item's GitHub repository, if any. The agent looks into the item and
proposes a plan before changing anything.

Promoting an item has an agent draft a GitHub issue for it, including why
you care (if you say), which you can then edit before creating it, or not.
The item is then linked into the new issue: they remain one action item, at
the issue's URL, keeping the original's data (tabs, due date, and so on).

Tuning the rules starts from an item that seems misprioritized: you say
in your editor what is wrong with its priority, and why, and then an agent
(in a new tmux window, when in tmux) reads your rules, the item's data and
score, and proposes a change, explaining its effect on the queue, before
editing `rules.conf`. `mq ui` picks up rule changes as soon as they are
saved. Keeping `rules.conf` under version control makes changes easy to
review and undo.

## Skill

[skills/monoqueue](../skills/monoqueue/SKILL.md) teaches agents to use the
queue themselves, through `mq`: to find items, explain their rank, triage
them, and so on. It does not need this plugin. To install it for Claude Code,
from a clone of this repository:

```shell
mkdir -p ~/.claude/skills
ln -s "$PWD/skills/monoqueue" ~/.claude/skills/
```

## Configuration

Agents are configured in `settings.conf` too:

```ini
[general]
about = I maintain open source software, and use monoqueue to prioritize
  my action items, which come from GitHub, forums, browser tabs, and more.

[agent]
model = sonnet

[triage]
model = haiku
```

In `[general]`:
- `about`: a few sentences about you and your work, giving agents context.
- `code_dir`: where clones of GitHub repositories live, as
  `<code_dir>/<owner>/<repo>` (default `~/code`).

In `[agent]`, defaults for all agents, which a section per action
(`[triage]`, `[work]`, `[promote]`, `[tune]`) may override:
- `command`: the agent command (default `claude`). It must accept Claude
  Code's options, and uses whatever account that command is logged in with.
- `model`: the model to use (default `sonnet`).
- `args`: extra arguments for interactive agents (work, tune) only, e.g.
  `--dangerously-skip-permissions`; triage and drafting always run with
  read-only tools.
- `timeout`: seconds to wait for triage and drafting (default 600).

And in `[promote]`:
- `repo`: where to create issues for items not clearly belonging to a
  particular repository, e.g. a public `tasks` repository of your own.
