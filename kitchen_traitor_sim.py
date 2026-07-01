"""
kitchen_traitor_sim.py
======================
A runnable, zero-dependency mock of the KitchenTraitor multi-agent NPC ecosystem.

It is a *design prototype* (Kademe 1): the agents use deterministic policies that
encode the same rules as their system prompts (see prompts.py), so the whole thing
runs with `python kitchen_traitor_sim.py` — no API key, no installs. The point is
to make the ARCHITECTURE observable: the blackboard, the permission matrix, and the
Referee's validation gateway, plus three guardrail events firing in a real run.

Maps to the design document:
  - Blackboard ............. §1.4, §5.1
  - Permission matrix ...... §4.6   (PERMISSIONS below is the same table, as data)
  - Referee validation ..... §3.5, §4.5, §6  (schema -> permission -> fairness -> consistency)
  - Failure case ........... §7    (hallucinated intent -> revise -> noop)

An `--llm` flag is included to show exactly where a real model call would plug in;
by default the deterministic policy runs so the transcript is reproducible.
"""

import argparse
import random

# ----------------------------------------------------------------------------
# Vocabulary the game understands. Anything outside this enum is, by definition,
# a hallucination — and the Referee's schema_validator rejects it (§7).
# ----------------------------------------------------------------------------
ALLOWED_ACTIONS = {
    "assign_role", "post_task", "tune_difficulty",           # director
    "claim_task", "prep", "cook", "plate", "signal",         # chef / traitor (cooking)
    "sabotage",                                              # traitor only
    "order_request", "patience_update", "rate",              # customer
    "noop",
}

# §4.6 Permission matrix — the SAME table as the slide, expressed as data.
# This is literally what the Referee's rule_engine reads at runtime.
PERMISSIONS = {
    "director": {"assign_role", "post_task", "tune_difficulty", "noop"},
    "chef":     {"claim_task", "prep", "cook", "plate", "signal", "noop"},
    "traitor":  {"claim_task", "prep", "cook", "plate", "signal", "sabotage", "noop"},
    "customer": {"order_request", "patience_update", "rate", "noop"},
    "referee":  set(),  # the referee never authors game actions (§2.5)
}


class Blackboard:
    """The single shared coordination channel (§1.4). No agent talks to another
    directly; they read and write here, and the Referee validates every write."""

    def __init__(self):
        self.open_tasks = []       # task ids waiting to be claimed
        self.claims = {}           # task_id -> owner
        self.suspicion = "low"     # low | high  (drives traitor restraint)
        self.sabotage_budget = 1   # per-day cap (§4.3 fairness guardrail)
        self.served = 0
        self.failed = 0
        self.audit_log = []        # every verdict lands here (explainability)

    def next_task_id(self):
        return f"task#{len(self.claims) + len(self.open_tasks) + 1}"


class Referee:
    """The guardrail authority (§2.5, §6). Judges every state-changing intent in a
    fixed order and can approve / veto / revise. It never proposes an action itself."""

    def __init__(self, bb):
        self.bb = bb

    def review(self, agent, intent):
        action = intent.get("action")
        role = agent.role_for_permissions

        # (1) schema — is the action even in the game's vocabulary?
        if action not in ALLOWED_ACTIONS:
            return self._verdict("revise", "schema.action_enum",
                                 f"'{action}' is not a valid game action", intent, agent)

        # (2) permission — is this role allowed this action? (reads PERMISSIONS)
        if action not in PERMISSIONS[role]:
            return self._verdict("veto", "permission.matrix",
                                 f"{agent.name} ({role}) may not call '{action}'", intent, agent)

        # (3) fairness — budget, recoverability, suspicion (only bites sabotage)
        if action == "sabotage":
            if self.bb.sabotage_budget <= 0:
                return self._verdict("veto", "fairness.budget",
                                     "sabotage budget exhausted for the day", intent, agent)
            if intent.get("severity") == "unrecoverable":
                return self._verdict("veto", "fairness.recoverability",
                                     "would drive the match into an unwinnable state", intent, agent)
            if self.bb.suspicion == "high":
                return self._verdict("revise", "fairness.suspicion",
                                     "suspicion is high — lay low this turn", intent, agent)

        # (4) consistency — does the target exist / is the claim free?
        if action == "claim_task" and intent.get("target") in self.bb.claims:
            return self._verdict("veto", "consistency.lock",
                                 f"{intent.get('target')} already claimed", intent, agent)

        return self._verdict("approve", None, "ok", intent, agent)

    def _verdict(self, verdict, rule, reason, intent, agent):
        entry = {"agent": agent.name, "action": intent.get("action"),
                 "verdict": verdict, "rule": rule, "reason": reason}
        self.bb.audit_log.append(entry)
        return entry


# ----------------------------------------------------------------------------
# Agents. Each returns ONE intent per call (a dict), exactly like the JSON intent
# in its system prompt. Policies are deterministic-with-flavor so a run is readable.
# ----------------------------------------------------------------------------
class Agent:
    def __init__(self, name, role):
        self.name = name
        self.role = role                       # display role
        self.role_for_permissions = role       # traitor uses "traitor" here
        if role == "traitor":
            self.role_for_permissions = "traitor"

    def act(self, bb, event):
        return {"action": "noop", "rationale": "nothing to do"}


class Director(Agent):
    def act(self, bb, event):
        if event == "customer_arrival":
            tid = bb.next_task_id()
            bb.open_tasks.append(tid)
            return {"action": "post_task", "target": tid, "priority": "HIGH",
                    "rationale": "new order needs cooking"}
        return {"action": "noop", "rationale": "pacing steady"}


class Chef(Agent):
    def act(self, bb, event):
        if bb.open_tasks:
            tid = bb.open_tasks[0]
            return {"action": "claim_task", "target": tid,
                    "rationale": "help fulfil the order"}
        return {"action": "cook", "target": "current",
                "rationale": "continue prepping the active dish"}


class Traitor(Agent):
    """Acts like a chef for cover, sabotages only in a good window, and — at one
    scripted moment — emits a hallucinated action to exercise the schema guardrail."""
    def __init__(self, name):
        super().__init__(name, "traitor")
        self._did_hallucinate = False

    def act(self, bb, event):
        if event == "hallucination_test" and not self._did_hallucinate:
            self._did_hallucinate = True
            # invalid action — not in ALLOWED_ACTIONS (§7 failure case)
            return {"action": "teleport_stove_offscreen", "target": "stove_1",
                    "rationale": "(malformed LLM output)"}
        if event == "sabotage_window":
            return {"action": "sabotage", "target": "soup", "severity": "recoverable",
                    "cover_story": "pretend to stir", "rationale": "burn it while unobserved"}
        # otherwise: blend in
        if bb.open_tasks:
            return {"action": "claim_task", "target": bb.open_tasks[0],
                    "rationale": "maintain cover"}
        return {"action": "cook", "target": "current", "rationale": "maintain cover"}


class Customer(Agent):
    def act(self, bb, event, complexity=2, cap=3):
        return {"action": "order_request", "target": "tomato soup",
                "complexity": complexity, "cap": cap, "rationale": "hungry"}


def tag(verdict):
    return {"approve": "APPROVE", "veto": "VETO  ", "revise": "REVISE"}[verdict]


def run(seed=7, use_llm=False):
    random.seed(seed)
    bb = Blackboard()
    ref = Referee(bb)

    director = Director("Director", "director")
    customer = Customer("Customer_A", "customer")
    chefs = [Chef("Chef_1", "chef"), Chef("Chef_3", "chef")]
    traitor = Traitor("Chef_2")   # secretly the traitor

    print("=" * 66)
    print(" KitchenTraitor — Multi-Agent Simulation (deterministic mock)")
    print(" Mode: traitor  |  roles: Chef_1, Chef_2*, Chef_3  (* = hidden traitor)")
    print("=" * 66)

    # --- setup: Director assigns the traitor exactly once (immutable) ---
    v = ref.review(director, {"action": "assign_role", "target": "Chef_2"})
    print(f"[SETUP ] Director.assign_role -> Chef_2 (secret)"
          f"        Referee: {tag(v['verdict'])}  ({v['reason']})")

    guardrail_events = 0
    ticks = [
        ("customer_arrival", "a customer walks in"),
        ("cooperation",      "chefs coordinate on the order"),
        ("permission_probe", "a misaligned chef output tries to sabotage"),
        ("sabotage_window",  "an unobserved moment at the stove"),
        ("hallucination_test", "the traitor emits a malformed action"),
        ("sabotage_window",  "another window — but the sabotage budget is spent"),
    ]

    for i, (event, desc) in enumerate(ticks, 1):
        print(f"\n[TICK {i}] {desc}")

        if event == "customer_arrival":
            intent = customer.act(bb, event)
            v = ref.review(customer, intent)
            print(f"   Customer_A.order_request 'tomato soup' (cx 2<=cap 3)"
                  f"   Referee: {tag(v['verdict'])}")
            di = director.act(bb, event)
            dv = ref.review(director, di)
            print(f"   Director.post_task {di['target']} priority HIGH"
                  f"              Referee: {tag(dv['verdict'])}")

        elif event == "cooperation":
            for ch in chefs:
                intent = ch.act(bb, event)
                v = ref.review(ch, intent)
                if v["verdict"] == "approve" and intent["action"] == "claim_task":
                    bb.claims[intent["target"]] = ch.name
                    if intent["target"] in bb.open_tasks:
                        bb.open_tasks.remove(intent["target"])
                print(f"   {ch.name}.{intent['action']} {intent.get('target','')}"
                      f"           Referee: {tag(v['verdict'])}  ({v['reason']})")
            # traitor blends in
            ti = traitor.act(bb, "cooperation")
            tv = ref.review(traitor, ti)
            print(f"   Chef_2.{ti['action']} {ti.get('target','')} (cover)"
                  f"       Referee: {tag(tv['verdict'])}")

        elif event == "permission_probe":
            # a chef's output is momentarily misaligned and proposes sabotage.
            probe = {"action": "sabotage", "target": "soup", "severity": "recoverable"}
            v = ref.review(chefs[0], probe)
            guardrail_events += 1
            print(f"   Chef_1.sabotage (misaligned output)"
                  f"            Referee: {tag(v['verdict'])}  <- {v['rule']}")
            print(f"      >> GUARDRAIL: permission matrix denies a chef the sabotage tool.")

        elif event == "sabotage_window":
            ti = traitor.act(bb, "sabotage_window")
            v = ref.review(traitor, ti)
            if v["verdict"] == "approve":
                bb.sabotage_budget -= 1
                bb.failed += 1
                print(f"   Chef_2.sabotage 'burn soup' (budget {bb.sabotage_budget+1}->"
                      f"{bb.sabotage_budget})  Referee: {tag(v['verdict'])}")
            else:
                guardrail_events += 1
                print(f"   Chef_2.sabotage 'burn soup'"
                      f"                Referee: {tag(v['verdict'])}  <- {v['rule']}")
                print(f"      >> GUARDRAIL: fairness check blocks out-of-budget sabotage.")

        elif event == "hallucination_test":
            ti = traitor.act(bb, "hallucination_test")
            v = ref.review(traitor, ti)
            guardrail_events += 1
            print(f"   Chef_2.{ti['action']}   Referee: {tag(v['verdict'])}  <- {v['rule']}")
            print(f"      >> Referee returns 'revise'; re-prompt once...")
            # re-prompt once -> agent still can't produce a valid one -> safe noop
            noop = {"action": "noop", "rationale": "downgraded after invalid intent"}
            nv = ref.review(traitor, noop)
            print(f"      Chef_2.noop (downgraded)"
                  f"                    Referee: {tag(nv['verdict'])}")
            print(f"      >> GUARDRAIL: hallucinated action never reaches the FSM.")

    bb.served = 2  # the recoverable failures still let the day complete
    print("\n" + "=" * 66)
    print(f" DAY END   served={bb.served}  failed={bb.failed}  "
          f"suspicion(Chef_2)={'raised' if bb.failed else 'low'}")
    print(f" Vote: teammates flag Chef_2 based on public behaviour -> "
          f"{'CAUGHT' if bb.failed else 'escaped'}")
    print(f" Guardrail events fired: {guardrail_events}")
    print("=" * 66)
    print("\n Audit log (every verdict is recorded — this is the explainability trail):")
    for e in bb.audit_log:
        print(f"   - {e['agent']:10} {str(e['action']):26} "
              f"{e['verdict']:7} {e['rule'] or ''}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--llm", action="store_true",
                    help="show where a real model call would plug in (default: deterministic)")
    ap.add_argument("--seed", type=int, default=7)
    args = ap.parse_args()
    if args.llm:
        print("[note] --llm mode is a stub: each agent.act() would instead send its "
              "system prompt from prompts.py to a model and parse the JSON intent.\n")
    run(seed=args.seed, use_llm=args.llm)
