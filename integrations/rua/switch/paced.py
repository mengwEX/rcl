"""Charge a fixed simulated delay before each RUA observation, including the first and final decisions."""

import hashlib
import json
import math
from collections import deque

from rcl import memory, scan
from rcl.adapter import Adapter
from rcl.compact import COMPACT, catalog
from rcl.conformance import check_catalog, check_tree
from rcl.language import RCLError, check_source
from rcl.session import Session

from ..contact.inference import checkpoint
from ..report import require
from ..rsi import fingerprint
from . import guides, panel, trials
from .signals import APPROACH, EARLIER, TICK

COST = 600
DEFAULT = ("separate_scans", "rescan", "separate_back", "rescan_back")
EARLY = tuple("early_"+m for m in DEFAULT)
METHODS = DEFAULT+EARLY
TWO = tuple(m for m in METHODS if "rescan" in m)
FIELDS = ("rule_fields", "rule_fields_back")
RULES = ("rule_list", "rule_list_back")+FIELDS
ALL = METHODS+RULES
FAST = EARLY+RULES
ROLE = """Operate a switch. Copy exactly ONE complete line from available_calls. No explanation or Markdown.
scan(count, first channel, second channel, red, red milliseconds, blue, blue milliseconds)
reads two lamps in the stated order and presses the lever for the time mapped to each measured color.
Each press includes release. With count 2 the client reads the next panel afresh after the first pair,
using the same channel order and color rule. With count 1 you choose again after the first pair.
Follow the user's order and both color durations even if one color is absent now."""
RULE_ROLE = """Operate a switch. Return ONE scan call. For available_calls copy one complete call.
For a template fill each {field} with one of its values and remove the braces.
No spaces, explanation or Markdown.
"""+ROLE.split("\n", 1)[1]


def directions(seed):
    """Counterbalance all four orders within each language and duration map in a 16-seed block."""
    colors, mapping, zh = panel.assignment(seed, 0)
    channels = ("left", "right")
    return (channels[(colors[0] == panel.BLUE) ^ (mapping[panel.RED] == 1000)],
            channels[(colors[1] == panel.BLUE) ^ zh])


def menu(tree, method):
    require(method in ALL, "Unknown scan method")
    count = 2 if method in TWO+RULES else 1
    form = scan.offer(tree, "left.hand.press_ms", "lever", 2, ("left", "right"), ("red", "blue"), count)
    rows = [s for s in form.choices() if s.startswith(f"scan({count},")]
    require(len(rows) == 16, "Unexpected switch vocabulary")
    return form, rows[::-1] if method.endswith("_back") else rows


def prompt(tree, text, history, sample, method):
    elapsed = tree["scene"]["tick"]*TICK
    if elapsed >= panel.OFF:
        return guides.COPY, "wait_remaining()"
    form, rows = menu(tree, method)
    body = dict(request=text, elapsed_ms=elapsed, previous=history,
                lights=dict(zip(("left", "right"), guides.readings(sample))), available_calls=rows)
    if method in FIELDS:
        del body["available_calls"]
        body.update(form.signature(2, reverse=method.endswith("_back")))
    return RULE_ROLE if method in RULES else ROLE, json.dumps(
        body, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def reading(tree, sample):
    labels = guides.readings(sample)
    return memory.channels(tree, {k: None if v == "unknown" else v
                                  for k, v in zip(("left", "right"), labels)}, rgb=sample["rgb"])


class Playback:
    """Reconstruct every input and dispatch. Only the simulator supplies new observations."""

    def __init__(self, host, render, logs, agent, images, saved):
        self.host, self.render, self.logs, self.agent = host, render, logs, agent
        self.images, self.saved = images, saved
        self.steps, self.frames, self.replies = deque(), deque(), deque()
        self.current = None
        if saved is not None:
            self.current = saved["start"]
            for t in saved["turns"]:
                self.steps.append(t["cost"])
                self.steps.extend(t["result"]["legs"])
                self.frames.extend(t["samples"])
                self.replies.append(t["generation"])
        self.observe()
        self.seen = {self.current["snapshot"]}

    def observe(self):
        if self.host:
            measured = self.host.observe()
            if self.saved is None:
                self.current = measured
            require(dict(measured, snapshot=self.current["snapshot"]) == self.current, "Physical state changed")
        check_tree(self.current)
        return self.current

    def call(self, source, key):
        before = self.current
        saved = self.steps.popleft() if self.saved is not None else None
        local = Session()
        local._bind(before)
        check = local.check(before["snapshot"], source, syntax=COMPACT, preview=True)
        require(check["status"] == "valid", "Bound compact call failed preflight")
        if self.host:
            snap = self.host.observe()["snapshot"]
            require(self.host.check(snap, source, syntax=COMPACT, preview=True) == check, "Device preflight changed")
            actual = self.host.run(key, snap, source, syntax=COMPACT)
            require(not self.host.last_fault and actual["before"] == snap and
                    actual["after"] == self.host.observe()["snapshot"], "Switch feedback lost")
        if saved is not None:
            receipt, self.current = saved["receipt"], saved["after"]
            if self.host:
                require(dict(actual, before=receipt["before"], after=receipt["after"]) == receipt,
                        "Receipt differs from simulation")
        else:
            receipt = actual
        after = self.observe()
        require(receipt["request_id"] == key and receipt["before"] == before["snapshot"] and
                receipt["after"] == after["snapshot"] and receipt["after"] not in self.seen and
                receipt["status"] in ("succeeded", "failed", "interrupted") and
                0 < receipt["elapsed_ms"] <= check["planned_ms"] and
                receipt["elapsed_ms"] == (after["scene"]["tick"]-before["scene"]["tick"])*TICK,
                "Inconsistent receipt or snapshot")
        self.seen.add(receipt["after"])
        if self.saved is not None:
            trials.measured(dict(tree=before, check=check, receipt=receipt), self.saved["trace"], self.logs)
        return dict(source=source, check=check, receipt=receipt, after=after)

    def sample(self, seed, branch, vision):
        sample = self.frames.popleft() if self.saved is not None else None
        png = None
        if self.render:
            png = trials.camera_view(self.render, self.current, seed, branch, vision)
            actual = guides.sample(png)
            if sample is not None:
                require(actual == sample, "Changed pixels at a scan boundary")
            sample = actual
            if self.images:
                path = self.images/(sample["rgb"]+".png")
                if not path.exists():
                    path.write_bytes(png)
        require(len(bytes.fromhex(sample["rgb"])) == 32, "Invalid camera hash")
        if panel.hidden(self.current["scene"]["tick"], vision):
            require(guides.readings(sample) == ["unknown", "unknown"], "Hidden signal disclosed")
        return sample, png

    def ask(self, role, user, png):
        gen = self.replies.popleft() if self.saved is not None else self.agent(role, user, png)
        require(isinstance(gen["raw"], str) and 0 < gen["output_tokens"] <= checkpoint()["budget"] and
                gen["input_tokens"] > 0 and 0 <= gen["seconds"] < math.inf, "Invalid generation")
        return gen


def operate(device, task, method, vision, seed, branch):
    turns, history, start = [], [], device.current
    for i in range(3):
        # Charge a round-trip cost using the local stand controller. It supplies no task decisions.
        cost = device.call(f"wait_ms({COST})", f"clock-{i}")
        require(cost["receipt"]["status"] == "succeeded", "Failed to hold posture during observation delay")
        tree = device.current
        check_catalog(tree, catalog(tree))
        sample, png = device.sample(seed, branch, vision)
        role, user = prompt(tree, task, history, sample, method)
        gen = device.ask(role, user, png)
        raw = gen["raw"]
        legs, samples = [], [sample]
        result = dict(status="succeeded", legs=legs)
        try:
            check_source(raw)
            if user == "wait_remaining()":
                if raw.strip() != user:
                    raise RCLError("NO_CHOICE", "Use the offered timer call")
                leg = device.call(user, f"agent-{i}-0")
                legs.append(leg)
                result["status"] = leg["receipt"]["status"]
            else:
                form, choices = menu(tree, method)
                if raw.strip() not in choices:
                    raise RCLError("NO_CHOICE", "Copy one offered scan rule")
                plan = form.prepare(raw, tree)
                while plan.remaining:
                    if legs:
                        observed, _ = device.sample(seed, branch, vision)
                        samples.append(observed)
                    before = device.current
                    light = reading(before, samples[-1])
                    source = plan.bind(before, light)
                    key = f"agent-{i}-{len(legs)}"
                    leg = device.call(source, key)
                    legs.append(leg)
                    plan = plan.advance(before, light, key, leg["receipt"], device.current)
        except RCLError as exc:
            result.update(status="failed" if legs else "rejected", error=exc.detail)
        turns.append(dict(tree=tree, cost=cost, samples=samples, light_sample=sample, rgb=sample["rgb"],
                          user_sha256=hashlib.sha256(user.encode()).hexdigest(), role=fingerprint(role),
                          generation=gen, result=result))
        if result["status"] != "succeeded" or not device.current["scene"]["remaining_ms"]:
            break
        history.append(dict(wrote=raw, measured_ms=[v["actual"] for leg in legs for v in leg["receipt"]["reports"]]))
    return start, turns, device.current


def episode(env, render, robot, settings, agent, method, vision, seed, branch, images=None, *, saved=None):
    approach = EARLIER if method in FAST else APPROACH
    driver = None
    if env:
        from .device import Station
        cfg = settings[robot]
        driver = Station(env, robot, seed, cfg["pose"], lead=cfg["lead"], monitored=True,
                         series=True, clock=True, approach_ms=approach)
    signals = list(trials.sensor(saved["trace"])) if saved else None
    device = Playback(Adapter(driver) if driver else None, render, signals, agent, images, saved)
    channels = directions(seed) if method in RULES else None
    task = panel.instruction(seed, channels=channels)
    start, turns, end = operate(device, task, method, vision, seed, branch)
    tool = next(n for n in start["nodes"] if n["path"] == "left.hand")
    require(tool["actions"]["press"]["approach_ms"] == approach, "Changed actuator schedule")
    trace = driver.trace() if driver else saved["trace"]
    require(start["scene"]["tick"] == 0 and end["scene"]["tick"] == trace["ticks"] and
            not device.steps and not device.frames and not device.replies, "Wrong length or extra records")
    return dict(seed=seed, robot=robot, branch=branch, instruction=task, operator=checkpoint(), method=method,
                vision=vision, start=start, turns=turns, end=end, trace=trace,
                outcome=panel.outcome(seed, branch, trace, channels=channels))


def audit(row, robot, settings, method, vision, seed, branch, *, env=None, render=None):
    fresh = episode(env, render, robot, settings, None, method, vision, seed, branch, saved=row)
    require(fingerprint(row) == fingerprint(fresh), "Changed timed episode")
