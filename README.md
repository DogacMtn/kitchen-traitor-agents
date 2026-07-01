# KitchenTraitor — Multi-Agent NPC Ecosystem (Prototype)

A runnable, **zero-dependency** mock of the multi-agent system designed for
*KitchenTraitor*, a hidden-traitor co-op cooking game. This prototype accompanies
the design document (`KitchenTraitor_MultiAgent_Design.md`) and the presentation
deck, and exists to make the **architecture observable** in a single run.

> Resit Project — *Design a Multi-Agent System* · Doğaç Ekin Metin, Istinye University

## What it demonstrates

The simulation runs one in-game "day" with five agents coordinating through a shared
blackboard, and shows the **Referee guardrail** catching three distinct failure modes
in a real run:

| Tick | Event | Guardrail that fires |
|------|-------|----------------------|
| 3 | a misaligned chef output proposes sabotage | **permission matrix** denies it |
| 5 | the traitor emits `teleport_stove_offscreen` | **schema** rejects → revise → safe `noop` |
| 6 | the traitor tries to sabotage again | **fairness/budget** veto (budget spent) |

Every verdict is written to an **audit log** — the explainability trail.

## Run it

```bash
python kitchen_traitor_sim.py            # deterministic transcript (no API key)
python kitchen_traitor_sim.py --seed 12  # different run
python kitchen_traitor_sim.py --llm      # shows where a real model call would plug in
```

Python 3.8+; standard library only. A captured run is in `sample_run.txt`.

## Files

- `kitchen_traitor_sim.py` — the engine: `Blackboard`, `Referee`, the five agents, the day loop.
- `prompts.py` — the five agents' system prompts, as code artifacts (mirrors §3 of the design doc).
- `sample_run.txt` — a captured transcript, ready to drop into slides as a mock execution.

## How it maps to the design document

| Concept | Where in the code | Doc section |
|---------|-------------------|-------------|
| Blackboard (single coordination channel) | `class Blackboard` | §1.4, §5.1 |
| Permission matrix | `PERMISSIONS` dict | §4.6 |
| Referee validation gateway | `class Referee.review()` (schema → permission → fairness → consistency) | §3.5, §4.5, §6 |
| Defence in depth | toolset limits + `PERMISSIONS` + `Referee` | §6 |
| Hallucination failure case | tick 5 in `run()` | §7 |
| Explainability / audit log | `Blackboard.audit_log` | §1.6, §8 |

## Scope & honesty

This is a **design prototype (Kademe 1)**, not the shipped game. Agent policies are
deterministic so the transcript is reproducible without an API key; the `--llm` flag
marks the exact seam where each `agent.act()` would instead send its system prompt to
a model and parse the returned JSON intent. The real-time execution layer (the game's
existing 8-state NavMesh FSM) is represented abstractly — per the design, cognition
(this code) and execution (the FSM) are deliberately separate layers.
