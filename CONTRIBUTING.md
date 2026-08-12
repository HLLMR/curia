# Contributing

Curia is early and opinionated. Before opening a PR, read [`CLAUDE.md`](CLAUDE.md)
— particularly the section on what this is *not*.

**The one rule that matters:** a fix isn't done until the generator is dead and a
guard asserts it stays dead. A PR that fixes an instance without removing the
mechanism, or without a test that fails if the shape returns, will be sent back.

- `python -m pytest tests/ -q` must pass
- New behavior needs a test that demonstrably fails without the change — revert
  your fix and watch it go red before you submit
