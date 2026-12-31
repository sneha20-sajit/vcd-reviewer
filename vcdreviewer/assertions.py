"""Bind assertion rules to VCD signals and sample settled timestamps."""

from collections import deque
import json
import re

from vcdreviewer.checks import find_clock
from vcdreviewer.expressions import Expression, truth

PROTOCOLS = {
    "valid-ready": "(valid && !ready) |=> (valid && $stable(data))",
    "req-ack": "req |-> ##[1:2] ack",
}
OPTIONS = {"name", "assert", "expr", "expression", "protocol", "clock", "edge", "reset",
           "reset_active", "severity", "bindings"}


def rule_specs(args):
    specs = [{"assert": text} for text in args.assertions]
    specs.extend({"protocol": name} for name in args.protocol)
    for path in args.rules:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
        rules = data.get("rules") if isinstance(data, dict) else data
        if not isinstance(rules, list) or not rules:
            raise ValueError(f"{path}: expected a nonempty rules array")
        specs.extend(rules)

    bindings = {}
    for group in args.bind:
        for pair in group.split(","):
            key, sep, value = pair.partition("=")
            if not sep or not key.strip() or not value.strip() or "=" in value:
                raise ValueError("--bind expects alias=signal pairs")
            bindings[key.strip()] = value.strip()
    if not specs and (bindings or args.fail_on_violation or args.reset or args.reset_active):
        raise ValueError("provide --assert, --protocol or --rules")
    for i, spec in enumerate(specs, 1):
        if not isinstance(spec, dict) or set(spec) - OPTIONS:
            raise ValueError(f"rule {i}: invalid rule object or unknown option")
        if sum(key in spec for key in ("assert", "expr", "expression", "protocol")) != 1:
            raise ValueError(f"rule {i}: provide a single assertion or protocol")
        for key, value in spec.items():
            if key == "bindings":
                if not isinstance(value, dict) or not all(isinstance(v, str) for v in value.values()):
                    raise ValueError(f"rule {i}: invalid bindings")
            elif not isinstance(value, str) or not value.strip():
                raise ValueError(f"rule {i}: expected nonempty string for {key}")
        if "reset_active" in spec and not (spec.get("reset") or args.reset):
            raise ValueError(f"rule {i}: reset_active requires reset")
        if "protocol" in spec and spec["protocol"] not in PROTOCOLS:
            raise ValueError(f"rule {i}: unknown protocol")
        spec["bindings"] = {**bindings, **spec.get("bindings", {})}
        spec.setdefault("reset", args.reset)
        spec.setdefault("reset_active", args.reset_active or "high")
        for key, choices in (("edge", ("posedge", "negedge")),
                             ("reset_active", ("high", "low")),
                             ("severity", ("info", "warning", "error"))):
            if key in spec and spec[key] not in choices:
                raise ValueError(f"rule {i}: invalid {key}")
    return specs


def resolve(signals, name, scalar=False):
    signals = list(signals)
    matches = [
        sig for sig in signals
        if name in sig.get("aliases", [sig["name"]])
    ]

    if not matches:
        # Some writers append the declared range to the reference token.
        for sig in signals:
            for alias in sig.get("aliases", [sig["name"]]):
                base = re.sub(r"\[[+-]?\d+:[+-]?\d+\]$", "", alias)
                if name in (base, base.rsplit(".", 1)[-1]):
                    matches.append(sig)
                    break

    if not matches:
        raise ValueError(f"unknown signal {name!r}")
    if len(matches) > 1:
        raise ValueError(f"ambiguous signal {name!r}, use its hierarchical name")

    sig = matches[0]
    if sig.get("real") or (scalar and sig["width"] != 1):
        raise ValueError(f"{name!r} must be a {'one-bit ' if scalar else ''}digital signal")
    return sig

def level(sig):
    return sig["stats"]["previous_value"] or "x" * sig["width"]


class Rule:
    def __init__(self, spec, signals, default_clock):
        self.inputs = {}
        bindings = spec["bindings"]

        def lookup(name, scalar=False):
            return resolve(signals.values(), bindings.get(name, name), scalar)

        def bind(name):
            sig = self.inputs[name] = lookup(name)
            return sig.get("indices", range(sig["width"] - 1, -1, -1))

        text = (spec.get("assert") or spec.get("expr") or spec.get("expression")
                or PROTOCOLS[spec["protocol"]])
        self.expr = Expression(text, bind)
        if "protocol" in spec:
            for name, sig in self.inputs.items():
                if name != "data" and sig["width"] != 1:
                    raise ValueError(f"protocol control {name!r} must be one bit")
        self.clock = None
        if self.expr.antecedent or self.expr.depth or "clock" in spec or "edge" in spec:
            clock = spec.get("clock") or default_clock
            self.clock = lookup(clock, True) if clock else find_clock(signals, None)
            if self.clock is None:
                raise ValueError("clocked assertion requires a clock (use --clock)")
        self.edge = "10" if spec.get("edge") == "negedge" else "01"
        self.last_clock = None
        self.reset = lookup(spec["reset"], True) if spec["reset"] else None
        self.active = "0" if spec["reset_active"] == "low" else "1"
        self.pending = deque()
        self.cycle = 0
        self.result = {
            "name": spec.get("name", spec.get("protocol", text)),
            "expression": text, "severity": spec.get("severity", "error"),
            "evaluations": 0, "triggers": 0, "passed": 0, "failed": 0,
            "cancelled": 0, "incomplete": 0, "first_failure": None,
        }

    def fail(self, time, snapshot, trigger_time, reason):
        self.result["failed"] += 1
        if self.result["first_failure"] is None:
            self.result["first_failure"] = {
                "time": time, "cycle": self.cycle, "trigger_time": trigger_time,
                "reason": reason, "signals": snapshot,
            }

    def sample(self, time, in_window):
        edge = True
        if self.clock:
            current = level(self.clock)
            edge = self.last_clock == self.edge[0] and current == self.edge[1]
            self.last_clock = current
        if not in_window:
            return
        # Even a reset pulse between clock edges cancels pending checks.
        if self.reset and level(self.reset) == self.active:
            self.result["cancelled"] += len(self.pending)
            self.pending.clear()
            self.expr.history.clear()
            return
        if not edge:
            return

        self.cycle += 1
        self.result["evaluations"] += 1
        snapshot = {name: level(sig) for name, sig in self.inputs.items()}
        expr = self.expr
        if expr.antecedent is None or truth(expr.antecedent(snapshot)) == "1":
            self.pending.append((self.cycle, time))
            self.result["triggers"] += 1

        # All obligations share a consequent. Evaluate it once per eligible
        # cycle, retiring each trigger on its earliest match or its deadline.
        if self.pending and self.pending[0][0] + expr.lower <= self.cycle:
            passed = truth(expr.consequent(snapshot)) == "1"
            limit = expr.lower if passed else expr.upper
            while self.pending and self.pending[0][0] + limit <= self.cycle:
                _, trigger = self.pending.popleft()
                if passed:
                    self.result["passed"] += 1
                else:
                    self.fail(time, snapshot, trigger, "deadline" if expr.antecedent else "invariant")
        expr.history.append(snapshot)

    def finish(self, time):
        if self.pending:
            snapshot = {name: level(sig) for name, sig in self.inputs.items()}
            self.result["incomplete"] = len(self.pending)
            while self.pending:
                _, trigger = self.pending.popleft()
                self.fail(time, snapshot, trigger, "incomplete")
        self.result["vacuous"] = bool(self.expr.antecedent and not self.result["triggers"])
        return self.result


class AssertionSuite:
    def __init__(self, specs, clock=None, timing=None):
        self.specs = specs
        self.clock = clock
        self.start = timing.start if timing else 0
        self.end = timing.end if timing else None
        self.rules = []
        self.time = None

    def bind(self, signals):
        for i, spec in enumerate(self.specs, 1):
            try:
                self.rules.append(Rule(spec, signals, self.clock))
            except ValueError as error:
                raise ValueError(f"rule {i}: {error}") from error

    def advance(self, time):
        # Flush before applying the next timestamp. Repeated #T blocks form
        # a single sample, irrespective of the order of clock/data records.
        if time == self.time:
            return
        if self.time is not None and (self.end is None or self.time <= self.end):
            for rule in self.rules:
                rule.sample(self.time, self.time >= self.start)
        self.time = time

    def finish(self, end_time):
        self.advance(None)
        stop = min(self.end, end_time) if self.end is not None else end_time
        return [rule.finish(stop) for rule in self.rules]
