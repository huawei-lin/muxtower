from pathlib import Path

from muxtower.runtimes.models import AgentState
from muxtower.runtimes.spec import load_runtimes


def test_terminal_runtime(tmp_path: Path) -> None:
    runtime = load_runtimes(None)["antigravity"]
    config = runtime.config
    assert config.binary == "agy" and not config.env and not config.mcp_env
    assert config.prompt_args == ["--prompt-interactive={prompt}"]
    assert config.resume == ["--conversation"]
    assert runtime.classify("Choose your color scheme:   │ preview\n✗ error: sample").state == AgentState.NEEDS_TRUST
    assert runtime.classify("Data Use").state == AgentState.NEEDS_TRUST
    assert runtime.classify("Review the Data Use settings").state == AgentState.UNKNOWN
    (tmp_path / "antigravity.toml").write_text('name = "antigravity"\n[env]\nSSH_CONNECTION = "local"\n')
    assert load_runtimes(tmp_path)["antigravity"].config.env == {"SSH_CONNECTION": "local"}
