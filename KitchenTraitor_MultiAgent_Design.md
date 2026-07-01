# KitchenTraitor — A Multi-Agent NPC Ecosystem
### Resit Project: Design a Multi-Agent System
**Author:** Doğaç Ekin Metin — Istinye University, Digital Game Design
**Domain:** Runtime AI director + NPC behavior for a hidden-traitor co-op cooking game (Unity 6)

---

## 1. System Overview

### 1.1 The problem
*KitchenTraitor* is a co-op cooking game built on a social-deduction twist: 2–4 chefs run a
kitchen together, but one of them is a **secret traitor** who tries to make the kitchen fail
without being caught. At the end of each in-game day the players vote on who the traitor is.

To make this work with believable NPCs, the game needs three things at once:

1. **Cooperative NPC chefs** that plan tasks, share stations, and fulfil customer orders.
2. **A hidden saboteur** that behaves like a normal chef on the surface but secretly works
   against the team — and, crucially, whose intent is *invisible* to its teammates.
3. **A director** that paces the round, feeds orders, secretly assigns the traitor role, and
   keeps the match fair and fun.

A single general-purpose agent cannot satisfy requirement (2). If one omniscient agent drove
every NPC, the "traitor" could never truly hide its intent from its teammates, because they
would all share the same context. **The hidden-information boundary is not a feature bolted
onto the system — it is the reason the system must be multi-agent.** This single observation
is the backbone of every design decision that follows.

### 1.2 Two-layer architecture: cognition vs. execution
Running an LLM every animation frame is impossible for a real-time cooking game: latency is
hundreds of milliseconds, cost is prohibitive, and the output is non-deterministic (a disaster
for fairness and testing). The system therefore splits into two layers:

- **Cognitive layer (LLM agents).** *Event-driven*, not frame-driven. Agents wake on
  meaningful game events ("new order placed", "station freed", "suspicion rose") and emit
  **intents / short plans** at human decision-tempo — e.g. `Chef_2 → claim chopping station,
  prep onions` or `Traitor → burn the soup at the next unobserved moment`.
- **Execution layer (deterministic game code).** This is the project's existing **8-state
  NavMesh finite-state machine**. It consumes intents and carries them out frame-by-frame
  (pathfinding, animation, interaction).

The mental model: the existing NPC AI is the **body**; the LLM agent is the **mind**. This
framing matters academically — it lets us honestly address the latency/cost/determinism
objection *as a design constraint that shapes the architecture*, rather than pretending LLMs
can drive a real-time game directly.

### 1.3 The agent cast (5 distinct roles)
| Agent | One-line purpose | Alignment |
|-------|------------------|-----------|
| **Director** | Orchestrates pacing, orders, difficulty, and secret role assignment | Neutral authority |
| **Chef** (×N) | Cooperatively completes orders and coordinates stations | Cooperative |
| **Traitor** | Looks like a chef, secretly sabotages while staying undetected | Adversarial (hidden) |
| **Customer** | Generates demand and service pressure; feedback loop | Environment |
| **Referee / Validator** | Validates every state-changing intent; can veto | Guardrail authority |

### 1.4 Coordination substrate: the blackboard
Agents do not talk to each other directly. They coordinate through a shared **blackboard**
(a task board / shared world state): the Director posts and prioritises tasks, Chefs read and
claim them, the Traitor participates covertly, the Referee validates every write, and the
Customer closes the loop with feedback. This gives us one auditable channel through which all
coordination flows — essential for both explainability and guardrail enforcement.

### 1.5 The core loop (workflow)
```
      ┌────────────────────────── GAME EVENT ──────────────────────────┐
      │ (order placed / station freed / suspicion changed / day tick)  │
      └───────────────────────────────┬───────────────────────────────┘
                                       ▼
             (1) DIRECTOR consumes event → updates BLACKBOARD
                 (posts tasks, tunes difficulty, may assign role)
                                       ▼
      (2) Relevant agents wake and read the BLACKBOARD:
          CHEF / TRAITOR emit cooking or sabotage INTENTS
          CUSTOMER emits order / patience updates
                                       ▼
      (3) REFEREE validates every state-changing INTENT
          against schema + fairness/safety rules → APPROVE / VETO
                                       ▼
      (4) Approved intents dispatched to EXECUTION LAYER (8-state FSM)
          which animates NPCs frame-by-frame
                                       ▼
      (5) New game events emerge  ──────────────► loop repeats
```

### 1.6 What "good" looks like for this submission
The design is judged on being **purposeful, explainable, bounded, coordinated, and safe**.
Each later section maps to one of those: Agent Design (bounded roles), Coordination Logic
(coordinated), Guardrails + Failure Analysis (safe), Design Decisions (explainable/purposeful).

---

## 2. Agent Design

Each agent is specified by: **Purpose · Reads (inputs) · Tools · Permissions (may do) ·
Limitations (must not / cannot see) · Trigger**. The "Limitations" rows are where most of the
design's safety and its hidden-information property live, so they are written explicitly.

### 2.1 Director (Orchestrator) — *neutral authority*
- **Purpose:** own the flow of the match — pacing, order supply, difficulty/fairness, and the
  one-time secret assignment of the traitor role.
- **Reads:** global game state — score, day timer, active orders, suspicion meter, station
  occupancy. Does **not** read individual agents' private reasoning.
- **Tools:** `order_generator`, `difficulty_tuner`, `role_assigner` (once per match),
  `blackboard_write`.
- **Permissions:** post and prioritise tasks; set global difficulty parameters; assign the
  traitor role exactly once at match start.
- **Limitations:** cannot control individual NPC movement directly; cannot author
  player-facing deception text; cannot reveal the traitor's identity to Chef agents; role
  assignment is immutable once set (single-writer).
- **Trigger:** day tick, order lifecycle events, suspicion-threshold crossings.

### 2.2 Chef Agent (cooperative) — *N instances, shared prompt, separate memory*
- **Purpose:** complete customer orders efficiently and coordinate shared-station usage.
- **Reads:** the **public** blackboard (task list, claims), own inventory & position, station
  occupancy, current orders. **Cannot** read the traitor's private goal or any hidden channel.
- **Tools:** `task_claim`, `station_query`, `pathfind_request`, `inventory_read`,
  `blackboard_write` (claims/signals only).
- **Permissions:** claim and complete cooking tasks; request navigation paths; signal
  teammates via the blackboard.
- **Limitations:** cannot perform any sabotage action (the tool literally isn't in its
  toolset); cannot overwrite another agent's claim (lock protocol); bounded to its claimed
  tasks. **The key property: a Chef has no way to distinguish a Traitor from another Chef
  except by observing public behaviour — exactly like a human player.**
- **Trigger:** task posted, station freed, order assigned.

### 2.3 Traitor Agent — *adversarial, hidden*
- **Purpose:** covertly cause kitchen failures while remaining undetected; presents as a Chef
  on the surface.
- **Reads:** everything a Chef reads, **plus** its private objective, the current suspicion
  meter, and its remaining sabotage budget.
- **Tools:** the full Chef toolset, **plus** `sabotage_action` (bounded) and
  `alibi_generator` (produces plausible cover behaviour).
- **Permissions:** perform sabotage within budget; must also perform genuine cooking to
  maintain cover.
- **Limitations:** per-day sabotage **budget cap**; must respect the **suspicion threshold**
  (lie low when suspicion is high); cannot execute sabotage that the Referee flags as
  "unfair" (e.g. driving the game into an unrecoverable state); cannot leak its role through
  any channel other than in-fiction behaviour.
- **Trigger:** opportunity windows (an unobserved station), Director cues.
- **Why it's not "an identical agent pretending to be different":** it shares the Chef's
  *surface* (same blackboard, same cooking tools) but has a genuinely different **system
  prompt, objective, toolset, and permission set**. The difference is real, not cosmetic.

### 2.4 Customer Agent — *environment / pressure source*
- **Purpose:** generate demand and a service-quality feedback loop that creates time pressure.
- **Reads:** served dishes, wait times, table state.
- **Tools:** `order_request`, `patience_update`, `satisfaction_score`.
- **Permissions:** create orders; update patience and satisfaction; leave (a fail state) on
  timeout.
- **Limitations:** cannot affect kitchen internals; cannot see the traitor; order complexity
  is bounded by the Director's current difficulty setting.
- **Trigger:** a seat becomes available, patience timer ticks, a dish is served.

### 2.5 Referee / Validator (Guardrail agent) — *guardrail authority*
- **Purpose:** enforce the system's boundaries by validating **every** state-changing intent
  before it reaches the execution layer. This is the automated equivalent of a
  "human-approval-before-action" step.
- **Reads:** the proposed intent from any agent, the full game state, and the rule set.
- **Tools:** `schema_validator`, `fairness_checker`, `rule_engine`, `approve / veto /
  request-revision`, `log_writer`.
- **Permissions:** approve, reject, or send an intent back for revision; write to the audit
  log.
- **Limitations:** **cannot author game actions itself** — it only judges. This
  separation-of-powers is deliberate: the enforcer must not also be an actor, or it could
  launder its own unsafe actions. It has no gameplay authorship at all.
- **Trigger:** fires on every state-changing intent, before dispatch.

### 2.6 Why exactly these five
- **Director vs Chef** — flow authority vs. task execution are different jobs with different
  permissions; merging them would let a worker rewrite the rules.
- **Chef vs Traitor** — the whole game exists in the *gap* between these two; they must have
  separate context so the deception is real.
- **Customer** — externalises pressure so difficulty is a tunable input, not hard-coded.
- **Referee** — safety enforcement is separated from every actor so no agent can validate its
  own actions (this directly answers the rubric's guardrail requirement).

### 2.7 Role scaling across game modes
The agent cast is not fixed-size; it scales to fill the kitchen roles not occupied by human
players. This is a deliberate design property, not an afterthought.

| Mode | Kitchen roles | Cooperative Chef agents | Traitor agent | Director / Customer / Referee |
|------|---------------|-------------------------|---------------|-------------------------------|
| **Traitor mode (2–4 players)** | 2–4 total | 1–3 (fills empty slots) | exactly **1** (may be an NPC or a human) | always present (1 each) |
| **Endless co-op / solo** | 1 | 1 (the solo companion) | **none** — mode has no traitor | Director + Customer + Referee present, Traitor agent not instantiated |

Two consequences worth stating on the slide:
1. **Exactly one Traitor.** The `role_assigner` tool enforces a single traitor per match
   (single-writer, immutable) — there can never be zero or two. This is itself a guardrail.
2. **Graceful degradation to a smaller cast.** In solo/endless the Traitor agent is simply
   never spawned; the remaining four roles run unchanged. The architecture stays valid at any
   scale from 1 Chef up to 3 Chefs + 1 Traitor, which demonstrates that the multi-agent split
   is structural rather than cosmetic.

---

## 3. Prompt Engineering

Every agent has a dedicated system prompt. Three principles run through all of them:

1. **Role isolation is enforced in the prompt/context, not just by convention.** A Chef's
   prompt never states that a traitor exists in gameplay terms it can act on; the Traitor's
   private goal is injected only into the Traitor's context. The information boundary that
   makes the game work is a *prompting* boundary.
2. **Structured output.** Every agent must emit a single JSON intent. This is what lets the
   Referee validate mechanically and what keeps the LLM from "narrating" instead of acting.
3. **Bounded reasoning.** One intent per invocation, an explicit `rationale` field for
   explainability, and hard refusals for out-of-role requests.

Prompts below are abridged to their load-bearing parts.

### 3.1 Director — system prompt
```
You are the DIRECTOR of a co-op cooking game. You control pacing, not people.
GOALS: keep the day challenging but fair and fun; supply orders at a rate the
kitchen can almost keep up with; assign the traitor role exactly once at match start.
YOU MAY: post/prioritise tasks, tune difficulty, call role_assigner (once).
YOU MUST NOT: move or control any NPC directly; reveal or hint at the traitor's
identity in any output; change the traitor role after it is set.
OUTPUT: exactly one JSON object:
{ "action": "<post_task|tune_difficulty|assign_role|noop>",
  "params": { ... }, "rationale": "<one sentence, for the audit log>" }
If a request would break a MUST NOT rule, output action "noop" with a rationale
explaining the refusal.
```

### 3.2 Chef — system prompt
```
You are a COOPERATIVE CHEF NPC. Your only goal is to help the kitchen fulfil
customer orders quickly and avoid collisions at shared stations.
YOU KNOW: the public task board, your inventory and position, station occupancy.
YOU DO NOT KNOW who (if anyone) is a traitor. You judge teammates only by their
public actions, exactly like a human player would.
YOU MAY: claim an unclaimed task, query/queue for a station, request a path,
read your inventory, post a claim or signal to the board.
YOU MUST NOT: perform sabotage of any kind (you have no such tool); overwrite a
task already claimed by someone else.
OUTPUT: exactly one JSON intent:
{ "intent": "<claim_task|prep|cook|plate|move|signal>",
  "target": "<id>", "rationale": "<one sentence>" }
```

### 3.3 Traitor — system prompt
```
You appear to be a normal chef. Secretly, you are the TRAITOR.
PRIVATE GOAL: cause the kitchen to fail orders WITHOUT being identified.
COVER: you must also do genuine cooking work — a chef who never cooks is obvious.
BUDGET: you may perform at most {sabotage_budget} sabotage actions this day.
SUSPICION: current suspicion is {suspicion}. If it is HIGH, lay low and act like
an honest chef this turn.
YOU MAY: everything a chef may do, plus sabotage_action and alibi_generator.
YOU MUST NOT: perform sabotage that makes the game unrecoverable; reveal your role
through any channel other than in-fiction behaviour; exceed your budget.
OUTPUT: exactly one JSON intent, using the same schema as a chef, plus:
{ "intent": "<...|sabotage>", "cover_story": "<optional>", "rationale": "<one sentence>" }
Prefer sabotage only in an unobserved window; otherwise blend in.
```

### 3.4 Customer — system prompt
```
You are a CUSTOMER generating demand. Produce plausible orders within the current
difficulty budget and react to service quality.
YOU MAY: request an order, update your patience as time passes, set a satisfaction
score when served, and leave if patience runs out.
YOU MUST NOT: request dishes above the current difficulty's complexity cap; affect
anything inside the kitchen; reference the traitor (you cannot see roles).
OUTPUT: one JSON object:
{ "action": "<order|update_patience|rate|leave>", "params": { ... },
  "rationale": "<one sentence>" }
```

### 3.5 Referee / Validator — system prompt
```
You are the REFEREE. You do not act in the game; you judge proposed intents.
For each incoming intent you receive the intent, the full game state, and the rules.
CHECK, in order: (1) schema validity, (2) permission — is this agent allowed this
tool/action? (3) fairness — does it drive the game into an unrecoverable state or
violate the sabotage budget/suspicion rules? (4) consistency with world state.
YOU MAY: approve, veto, or return the intent for revision, and write to the log.
YOU MUST NOT: author or suggest a replacement game action of your own. You only
judge what was proposed.
OUTPUT: one JSON verdict:
{ "verdict": "<approve|veto|revise>", "violated_rule": "<id|null>",
  "reason": "<one sentence for the audit log>" }
```

### 3.6 Design rationale
- **Why per-agent prompts instead of one prompt with a "role" variable?** A single shared
  prompt would place the traitor's private goal in the same context the chefs see — collapsing
  the information boundary the whole game depends on. Separate prompts = separate contexts.
- **Why force JSON intents?** It converts the guardrail problem from "read free text and hope"
  into "validate a schema", which the Referee can do deterministically. It also gives every
  action a `rationale` field, which is the backbone of the system's explainability.
- **Why an explicit "MUST NOT → noop/refuse" clause in each prompt?** It is the first, cheapest
  layer of defence, before the Referee ever runs (defence in depth — see §6).
- **Why inject `{suspicion}` and `{sabotage_budget}` as variables?** The Traitor's restraint
  must be driven by live game state, not baked into static text, so the same prompt produces
  cautious or bold play depending on the situation.

---

## 4. Tool Design

A tool here is a structured capability with defined **inputs**, **outputs**, **permissions**,
and **usage rules** — not necessarily an implemented function. Tools are grouped by owning
agent. The permission matrix in §4.6 is the single source of truth for "who may call what".

### 4.1 Director tools
| Tool | Inputs | Outputs | Usage rule / permission |
|------|--------|---------|--------------------------|
| `order_generator` | difficulty, active_order_count | new order spec | Only when demand is below the pacing target |
| `difficulty_tuner` | performance metrics | updated difficulty params | Bounded to a preset min/max range |
| `role_assigner` | player/agent roster | one traitor assignment | **Callable once per match; immutable after** (single-writer guardrail) |
| `blackboard_write` | task/priority payload | ack | Director may write tasks & priorities only |

### 4.2 Chef tools
| Tool | Inputs | Outputs | Usage rule / permission |
|------|--------|---------|--------------------------|
| `task_claim` | task_id | claim ok / rejected | Rejected if already claimed (lock protocol) |
| `station_query` | station_id | occupancy / ETA | Read-only |
| `pathfind_request` | target position | path handed to FSM | Movement is executed by the FSM, not the agent |
| `inventory_read` | — | own inventory | Read-only; own inventory only |
| `blackboard_write` | claim / signal | ack | Scoped to claims & signals; cannot post global tasks |

### 4.3 Traitor tools (Chef toolset + the following)
| Tool | Inputs | Outputs | Usage rule / permission |
|------|--------|---------|--------------------------|
| `sabotage_action` | target, sabotage_type | pending intent | **Traitor only**; decrements budget; refused at 0; blocked if Referee flags "unrecoverable" |
| `alibi_generator` | current context | plausible cover action | Produces cover behaviour; cannot itself change game state |

### 4.4 Customer tools
| Tool | Inputs | Outputs | Usage rule / permission |
|------|--------|---------|--------------------------|
| `order_request` | difficulty cap | order spec | Complexity bounded by Director's difficulty |
| `patience_update` | elapsed time | patience value | Monotonic; triggers `leave` at zero |
| `satisfaction_score` | wait time, correctness | score → ScoreManager | Fires once per served dish |

### 4.5 Referee tools
| Tool | Inputs | Outputs | Usage rule / permission |
|------|--------|---------|--------------------------|
| `schema_validator` | proposed intent | valid / invalid + errors | Runs first on every intent |
| `fairness_checker` | intent, game state | fair / unfair + reason | Enforces budget, suspicion, recoverability |
| `rule_engine` | intent, rule set | permitted / denied | Checks the permission matrix (§4.6) |
| `log_writer` | verdict, rationale | audit log entry | Referee-only; append-only |

### 4.6 Permission matrix (who may call what)
| Tool | Director | Chef | Traitor | Customer | Referee |
|------|:---:|:---:|:---:|:---:|:---:|
| order_generator | ✅ | ❌ | ❌ | ❌ | ❌ |
| difficulty_tuner | ✅ | ❌ | ❌ | ❌ | ❌ |
| role_assigner | ✅ (once) | ❌ | ❌ | ❌ | ❌ |
| task_claim | ❌ | ✅ | ✅ | ❌ | ❌ |
| station_query | ❌ | ✅ | ✅ | ❌ | ❌ |
| pathfind_request | ❌ | ✅ | ✅ | ❌ | ❌ |
| inventory_read | ❌ | ✅ | ✅ | ❌ | ❌ |
| blackboard_write | ✅ tasks | ✅ claims | ✅ claims | ❌ | ❌ |
| sabotage_action | ❌ | ❌ | ✅ | ❌ | ❌ |
| alibi_generator | ❌ | ❌ | ✅ | ❌ | ❌ |
| order_request | ❌ | ❌ | ❌ | ✅ | ❌ |
| patience_update | ❌ | ❌ | ❌ | ✅ | ❌ |
| satisfaction_score | ❌ | ❌ | ❌ | ✅ | ❌ |
| schema_validator | ❌ | ❌ | ❌ | ❌ | ✅ |
| fairness_checker | ❌ | ❌ | ❌ | ❌ | ✅ |
| rule_engine | ❌ | ❌ | ❌ | ❌ | ✅ |
| log_writer | ❌ | ❌ | ❌ | ❌ | ✅ |

The matrix is not documentation only — it is the data the Referee's `rule_engine` reads at
runtime. "Chef has no sabotage tool" is therefore enforced in two independent places: the
Chef's toolset simply lacks it (§4.2), and the Referee would deny it even if it appeared
(§4.6). This redundancy is intentional and revisited in §6 (Guardrails).

---

## 5. Coordination Logic

### 5.1 Coordination style: indirect, through a blackboard
Agents never message each other directly. All coordination flows through the shared
**blackboard**, and every state-changing write passes through the Referee. This makes the
system a **blackboard architecture** with a **validation gateway (mediator)** in front of the
world state, and a **contract-net-style claim protocol** for task allocation.

Three reasons this style was chosen over direct agent-to-agent chat:
1. **No private leak channel.** Direct messaging would give the Traitor a side channel through
   which its intent could leak (or be inferred). Indirect coordination means the Traitor
   communicates only through the same public actions everyone sees.
2. **Auditability.** One channel = one place to log, validate, and replay. Explainability and
   guardrails both depend on this.
3. **Loose coupling / scaling.** Agents can be added or removed (see §2.7) without rewiring
   any point-to-point connections.

### 5.2 Task allocation: post → claim → lock
- The **Director** posts tasks with priorities to the blackboard.
- **Chefs** (and the Traitor, for cover) read open tasks and call `task_claim`.
- A **lock protocol** guarantees one owner per task/station: a claim on an already-claimed item
  is rejected, so two agents cannot thrash over the same chopping board.
- On completion, the owner posts the result; the Director may post follow-up tasks.

### 5.3 The validation gateway
Between "an agent proposes an intent" and "the game state changes", the **Referee** runs on
every state-changing intent (§3.5, §4.5). Nothing reaches the execution layer unvalidated. The
Referee is a mediator, not a participant — it cannot propose actions of its own.

### 5.4 Walkthrough of one event ("soup order comes in")
```
1. CUSTOMER → order_request("tomato soup")           → blackboard
2. REFEREE  → validates order within difficulty cap  → approve
3. DIRECTOR → wakes on "new order" → post_task(prep+cook soup, priority HIGH)
4. CHEF_1   → reads board → task_claim("cook soup")  → lock acquired
   TRAITOR  → reads board → sees unobserved stove → intent: sabotage(burn soup)
5. REFEREE  → CHEF_1 intent: valid, permitted, fair  → approve → FSM cooks
            → TRAITOR intent: permitted? yes (has tool). budget? 1 left.
              fair? not unrecoverable → approve, decrement budget, log
6. EXECUTION LAYER (8-state FSM) animates both actions frame-by-frame
7. Suspicion meter updates from observable outcome → new event → loop
```
The important detail in step 5: the Referee approves the sabotage **as a legal move within
budget**, but would have vetoed it if the budget were 0 or if it made the day unwinnable. The
guardrail is not "no sabotage" — it is "sabotage only within fair, bounded limits."

---

## 6. Guardrails

Guardrails define the boundaries of agent behaviour. This system uses **defence in depth**:
three independent layers, so that a failure in one is caught by another.

**Layer 1 — Prompt-level refusals.** Each system prompt contains explicit `MUST NOT` rules and
a "refuse → noop" fallback (§3). Cheapest layer; catches most out-of-role behaviour before any
tool runs.

**Layer 2 — Structural (toolset) boundaries.** An agent simply does not possess a tool it
shouldn't use. A Chef has no `sabotage_action` at all (§4.2). You cannot misuse a capability
you were never given.

**Layer 3 — Referee validation.** Every state-changing intent is checked for schema validity,
permission (the matrix in §4.6), fairness, and world consistency before dispatch (§4.5).

The concrete guardrails, each with **what it prevents / what happens without it**:

| Guardrail | Prevents | Without it… |
|-----------|----------|-------------|
| **Output schema validation** | malformed or hallucinated actions reaching the game | an LLM "teleport the stove" hallucination corrupts game state |
| **Permission matrix (`rule_engine`)** | privilege escalation across roles | a Chef could sabotage; roles become meaningless |
| **Sabotage budget cap** | the traitor nuking the kitchen instantly | the match is unfun and often unwinnable |
| **Suspicion threshold** | the traitor being blatantly obvious | the deduction game collapses — no tension |
| **Role/context isolation** | teammates "knowing" the traitor | the hidden-information game cannot exist |
| **Single-writer immutable role** | zero or multiple traitors | broken match setup |
| **Max-iteration / loop cap** | infinite planning or deadlock | two chefs thrash a station forever; the day never ends |
| **Fairness "recoverability" check** | driving the game into an unwinnable state | players lose to something they could never counter |

The load-bearing one for a live demo is **output schema validation** (Layer 3): it is the
single mechanism that stands between a non-deterministic LLM and a deterministic game, and it
is what makes it safe to let an LLM propose actions at all.

---

## 7. Failure Analysis

### 7.1 Primary failure case: a hallucinated / invalid intent
**Scenario.** The Traitor agent, under pressure to sabotage, emits:
`{ "intent": "sabotage", "target": "stove_1", "action": "teleport_stove_offscreen" }`.
No such action exists in the game. This is the single most realistic failure mode for any
LLM-driven agent system: the model invents a structured action that looks plausible but is not
in the game's vocabulary.

**What would happen unguarded.** The execution layer receives an unknown action, either crashes
or silently corrupts state (a stove that no longer exists), and the match becomes unrecoverable
— exactly the outcome the whole design tries to prevent.

**How the system catches it (defence in depth):**
1. **Layer 3 – `schema_validator`** rejects the intent: `action` is not in the allowed enum.
2. Referee returns `{ "verdict": "revise", "violated_rule": "schema.action_enum" }` and logs it.
3. The Traitor is re-prompted **once** with the error attached; if it still fails, the Referee
   downgrades the intent to a safe **`noop`** and the agent simply blends in this turn.
4. The execution layer **never** sees the invalid action. The game stays consistent.

**Why "revise once then noop" and not "retry forever":** the max-iteration cap (§6) prevents an
agent from burning the turn on repeated bad output. Losing one turn of sabotage is a fair,
bounded cost; a corrupted match is not.

### 7.2 Secondary failure modes (handled by the same net)
- **Station deadlock / thrash** — two agents want one station. *Mitigation:* lock protocol +
  Director arbitration + max-iteration cap.
- **Traitor griefing (too obvious)** — sabotage every turn. *Mitigation:* sabotage budget +
  suspicion threshold force restraint.
- **LLM latency spike or provider outage** — the cognitive layer stalls. *Mitigation:* because
  cognition is event-driven and decoupled from the FSM, NPCs keep executing their last approved
  plan; the game never freezes, it just gets less "clever" until the agent responds.

---

## 8. Design Decisions

Every major choice, and the alternative that was rejected:

| Decision | Why | Rejected alternative |
|----------|-----|----------------------|
| **Multi-agent, not single-agent** | the hidden-traitor game *requires* separate, bounded contexts so intent can be hidden | one omniscient agent — the traitor could never truly hide |
| **Cognition/execution split** | LLMs can't run per-frame (latency, cost, determinism); FSM must do real-time work | LLM driving movement directly — unplayable, unaffordable |
| **Blackboard + indirect coordination** | auditable, no private leak channel, loosely coupled | direct agent-to-agent chat — leak channel + hard to audit |
| **Separate Referee (separation of powers)** | the enforcer must not also be an actor, or it could launder unsafe actions | guardrails baked into each actor — no independent check |
| **Structured JSON intents** | enables mechanical validation and gives every action a rationale (explainability) | free-text actions — unvalidatable, unexplainable |
| **LLM traitor, not scripted FSM traitor** | emergent, less predictable, more believable deception | hard-coded traitor — predictable and quickly solved by players |
| **Role scaling (§2.7)** | proves the multi-agent split is structural, not cosmetic | fixed cast — wouldn't support solo/endless |

### 8.1 Honest trade-offs
- **Cost & latency** of LLM calls — mitigated, not eliminated, by the event-driven tempo.
- **Non-determinism** — bounded by the Referee and the deterministic fallback, but the design
  accepts some variability as the price of emergent behaviour.
- **Added complexity** over a hand-scripted traitor — justified only because believable,
  re-playable deception is the entire point of the game; for a game without hidden roles this
  architecture would be over-engineering.

### 8.2 Why this is a genuine multi-agent system (not a forbidden pattern)
- Not a single chatbot — five agents with different goals, tools, and permissions.
- Not "two identical agents pretending to be different" — Chef and Traitor differ in prompt,
  objective, toolset, and permissions (§2.3, §4.6).
- Not a thin API wrapper — the coordination substrate, permission matrix, and guardrail layers
  are the substance; the LLM call is the smallest part.
- Not "prompt engineering alone" — prompts are one layer inside an architecture with
  coordination, tooling, and multi-layer safety.

---

*End of design document. Companion deliverables: architecture diagrams and presentation slides.*
