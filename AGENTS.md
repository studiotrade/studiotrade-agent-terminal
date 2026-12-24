# For agents

To use the terminal, read [the skill](skills/agent-terminal/SKILL.md). This page covers setup and changes.

## Set it up

From this folder:

```bash
./agent-terminal status
```

To use it from any folder, link the command and the skill. Ask first: this changes the person's home folder. Codex reads `~/.agents/skills` instead of `~/.claude/skills`.

```bash
mkdir -p ~/.local/bin ~/.claude/skills
ln -s "$PWD/agent-terminal" ~/.local/bin/agent-terminal
ln -s "$PWD/skills/agent-terminal" ~/.claude/skills/agent-terminal
```

For MCP, add a server that runs `<full path here>/agent-terminal mcp`.

Settings and watches live in `~/.agent-terminal/`.

## Real share prices

These need a free Alpaca paper trading key. Ask the person you work for to:

1. Open a paper trading account at alpaca.markets and create a key. It starts with `PK`.
2. Put it in `~/.agent-terminal/config.json` themselves, so it never appears in chat:

```json
{"alpaca": {"key": "PK...", "secret": "..."}}
```

3. Run `chmod 600 ~/.agent-terminal/config.json`.

## Add a source

Copy `agent_terminal/sources/coinbase.py`, change it, give it its own `name`, and save it in `~/.agent-terminal/sources/`. It loads on the next command. Only do this when asked, because it runs with full access to the computer.

## Change this code

1. Make a branch for one thing.
2. Run `python3 -m unittest`. If you changed a source, also run `python3 -m tests.live`, which compares it with the exchange.
3. If you changed `agent_terminal/`, run `python3 -m tests.gaps <files>`. It breaks them on purpose and lists what no test notices.
4. Open a pull request. Say plainly what changed, and paste real output. The one exception is your own account: its
   balances, positions, orders and account number never go on GitHub. Make those numbers up, and say you did.

GitHub runs the tests and a style check. When they pass, it's merged as one commit.

When something goes wrong, make it impossible, or add a check that fails and says how to fix the cause. Then look for the same mistake elsewhere. Don't add a rule here unless it takes judgment. If an answer needs explaining, give its fields better names.

If your change loosens or removes a check, say so in the first line of the pull request and wait for the maintainer.

Comments fail a check. Use a better name, a type or a test.

What needs judgment:

- A source's words stay as written. Put our figures beside them.
- A missing number stays missing. Never turn it into zero or a guess.
- Test things that could really go wrong. Delete what nobody uses.
