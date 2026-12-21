"""Compatibility entry point for a running CLI that cached the old stdio command."""

import runpy
from pathlib import Path

if __name__ == "__main__":
    runpy.run_path(str(Path(__file__).with_name("agy_bridge.py")))["mcp"]()
