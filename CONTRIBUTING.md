# Contributing to muxtower

muxtower is designed to be fast, lightweight, and focused on managing CLI agents. It is not an IDE. Reviewing an agent’s changes fits that purpose. Building a code editor or debugger does not.

muxtower is built for mobile and desktop browsers. The web app talks to the daemon through an HTTP API and uses WebSockets for live updates. The daemon can serve the app, or the app can be hosted separately.

muxtower acts as scaffolding around CLI agents. Without muxtower, each agent should run exactly as it always has. With muxtower, people can manage those same agents across machines from a phone. The two should be able to evolve independently.

Keep the native CLI usable as it evolves. A new command should work in Terminal before muxtower knows about it. Use [public interfaces](docs/design.md#choosing-an-agent-interface) where they help.

Hardcoded workarounds can break with the next CLI update.

Claude Code Remote Control is an exception. It relies on an undocumented interface, but frequent use justifies the extra maintenance.

## Contribution

### Welcome contributions

| Area | Examples |
| --- | --- |
| Core reliability | Accurate state detection, session recovery, reliable message delivery |
| Performance | Lower CPU and memory use, less network traffic, faster rendering |
| Support for new agents | Runtime definitions, hooks, state detection, usage tracking |
| Everyday interactions | Mobile usability, attachments, input, navigation |
| Multi-device management | Node connections, synchronization, recovery after disconnects |
| Security and privacy | Permission isolation, credential protection |
| Architecture | Less duplication, looser coupling, easier extension |

### Pull requests generally declined

- Hardcoded checks for specific agents, devices, roles, or personal settings in shared code
- Changes that bypass runtime definitions, registries, or capability checks
- Features or settings tailored to one person’s workflow
- Features that duplicate what an agent or IDE already does
- Heavy dependencies for rarely used features
- Changes that slow down core workflows to support optional features
