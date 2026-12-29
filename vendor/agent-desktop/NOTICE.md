# agent-desktop attribution

agent-desktop by Vercel Labs, Apache License 2.0.
Upstream: https://github.com/vercel-labs/agent-desktop
Pinned version: 1.4.1 (see manifest.json for npm integrity).

JARVIS uses the unmodified agent-desktop CLI as a Windows UIA
substrate behind friday/human/executor_core.py. No agent-desktop
source is copied into JARVIS; the binary is installed separately
(scripts/install_agent_desktop.py) and may be placed in this
directory. Apache-2.0 licence text: https://www.apache.org/licenses/LICENSE-2.0
