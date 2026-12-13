"""Session token usage and context pressure: what each session's agent used, read from its own logs.

A runtime's TOML says how (`[usage]`, `spec.py`): which reader its logs take (`readers.py`, keyed by format), the
model windows and API prices (an estimate, data only), and where the agent keeps its auto-compact window, if it
says (`compact.py`). Not plan usage (`subscriptions/`), which cannot be split per session; not `usage/`, which is
what the daemon process uses."""
