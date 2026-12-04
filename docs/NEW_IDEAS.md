# New ideas

Ideas that came up while working through IDEAS.md. Same shape: what we know, a
first step.

## A failed refresh is invisible

When `codegraph refresh` crashes (seen while developing: a NameError in the
bytecode merge), the old graph stays, the MCP server's auto-refresh writes
the traceback to the refresh log and nothing else. The agent keeps getting a
`[stale graph]` note saying a rebuild ran, then the note says "call refresh"
again; it never learns that refresh is broken.

First step: record the exit status of the last refresh in `.codegraph/`
(`last_refresh.json`: ok/failed, time, last lines of stderr) and put
"the last rebuild failed: <one line>" into the stale note and `status`.
