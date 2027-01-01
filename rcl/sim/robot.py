"""One RCL session controlling an unmodified HumanoidBench episode."""

from contextlib import ExitStack
from uuid import uuid4

import numpy as np

from ..checker import check_clock
from ..language import DIRECTIONS, PROFILE, SCENE_PROFILE, RCLError
from ..session import Session
from . import backend
from .metrics import Episode


def _cap(lock, **options):
    return dict(enabled=True, locks=[lock], min_ms=100, max_ms=10000, **options)


class Humanoid(Session):
    def __init__(self, task="reach", robot="h1hand", seed=0, profile=SCENE_PROFILE,
                 compensate=False, balance=True, on_tick=None, sweep=None, two_hands=False, park_m=None,
                 fingertips=False, finger_names=False, interrupt_pads=False, hold_pads=False, hold_hands=False,
                 hold_hand_poses=False):
        if profile not in (PROFILE, SCENE_PROFILE):
            raise ValueError("Unsupported profile")
        self.task, self.robot, self.profile = task, robot, profile
        if fingertips and (profile != SCENE_PROFILE or task != "stand" or robot != "h1hand"
                           or not balance or two_hands or compensate):
            raise ValueError("Index-pad motion requires balanced H1Hand Stand without Reach/Push options")
        self.fingertips = fingertips
        if finger_names and not fingertips:
            raise ValueError("Named finger directions require index-pad control")
        self.finger_names = finger_names
        if (interrupt_pads or hold_pads) and not fingertips:
            raise ValueError("Pad interruption and holding require index-pad control")
        self.interrupt_pads = interrupt_pads
        self.hold_pads = hold_pads
        if type(hold_hands) is not bool or type(hold_hand_poses) is not bool or hold_hands and hold_hand_poses:
            raise ValueError("Select one hand feedback mode")
        if (hold_hands or hold_hand_poses) and (robot != "g1" or task != "stand" or not balance):
            raise ValueError("Hand feedback on waits requires balanced G1 Stand")
        self.hold_hands, self.hold_hand_poses = hold_hands, hold_hand_poses
        if two_hands and (profile != SCENE_PROFILE or compensate):
            raise ValueError("Two-hand Push requires humanoid/0.2 without compensation")
        self.two_hands = two_hands
        if park_m is not None and not two_hands:
            raise ValueError("Parking an inactive hand requires the two-hand policy")
        self.park_m = None if park_m is None else tuple(park_m)
        if sweep is not None:
            from copy import deepcopy

            from ..sweep import check_sweep
            if task != "push" or profile != SCENE_PROFILE:
                raise ValueError("A sweep calibration is available only for humanoid/0.2 Push")
            check_sweep(sweep, dict(max_points=8, min_segment_ms=100, min_ms=100, max_ms=10000), 20)
            sweep = deepcopy(sweep)
        self.sweep = sweep
        self.compensate, self.balance, self.on_tick = compensate, balance, on_tick
        with ExitStack() as stack:
            self.env = stack.enter_context(backend.create(robot, task, two_hands=two_hands))
            self.u = self.env.unwrapped
            self.reset(seed)
            self._resources = stack.pop_all()

    def reset(self, seed):
        obs = backend.reset(self.env, seed)
        self.episode = Episode(self.task, self.u, obs, seed, self.env.spec.max_episode_steps,
                               two_hands=self.two_hands)
        if self.robot == "g1":
            from .g1 import G1StandController
            self.controller = G1StandController(self.u, self.balance)
        elif self.task == "stand":
            self.controller = backend.StandController(self.u, self.balance)
        elif self.two_hands:
            self.controller = backend.TwoHandController(self.u, self.park_m)
        else:
            self.controller = backend.ReachController(self.u, self.compensate)
        self.pads = {}
        self._pad_holds = []
        self._holding_hands = False
        if self.fingertips:
            from .fingertip import IndexPad
            self.pads = {side + ".hand.index": IndexPad(self.u, side) for side in ("left", "right")}
        self._bind(self._capabilities())
        self._refresh()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    def close(self):
        self._resources.close()

    def _capabilities(self):
        nodes = []

        def add(path, role, **actions):
            nodes.append(dict(path=path, role=role, state={}, actions=actions))

        new = self.profile == SCENE_PROFILE
        pose = self.task == "stand"
        add("body", "body")
        if new and pose and self.balance:
            nodes[-1]["actions"]["stand"] = dict(
                _cap("body"), min_ms=500, min_head_m=self.controller.min_head_m, min_upright=0.9, settle_ms=200)
        add("head", "head")
        for side in ("left", "right"):
            add(side, "side")
            hand = f"{side}.hand"
            add(hand, "hand")
            actions = nodes[-1]["actions"]
            if pose or self.two_hands or side == "left":
                actions["move"] = _cap(
                    hand if pose else "body", directions=list(DIRECTIONS), frame="body",
                    max_m=0.18 if pose else 4.0, tolerance_m=0.015 if pose else 0.05,
                )
            if new and not pose and (self.two_hands or side == "left"):
                actions["reach"] = _cap(
                    "body", frame="world", modes=["track", "linear"],
                    low_m=self.controller.low.tolist(), high_m=self.controller.high.tolist(),
                    tolerance_m=0.05,
                )
                actions["path"] = _cap(
                    "body", frame="world", max_points=8, min_segment_ms=100,
                    low_m=self.controller.low.tolist(), high_m=self.controller.high.tolist(),
                    max_via_error_m=0.18, tolerance_m=0.05,
                )
                if self.sweep:
                    actions["path"]["sweep"] = self.sweep
            if pose:
                for path in self.controller.fingers:
                    if path.startswith(hand + "."):
                        curl = _cap(path, min_fraction=0.0, max_fraction=1.0, tolerance_fraction=0.08)
                        curl["min_ms"] = self.controller.min_curl_ms
                        add(path, "finger", curl=curl)
                        if path in self.pads:
                            move = self.pads[path].capability(finger_names=self.finger_names)
                            if self.interrupt_pads:
                                move["revision_tick_ms"] = 20
                            nodes[-1]["actions"]["move"] = move
            add(f"{side}.foot", "foot")
        return dict(profile=self.profile, robot=self.env.spec.id, snapshot=uuid4().hex, nodes=nodes)

    def _refresh(self):
        u, episode = self.u, self.episode
        origin = u.data.body("pelvis").xpos
        rotation = backend.horizontal_frame(u)
        support = episode.support(u)
        self._nodes["body"]["state"]["support"] = support
        sites = {}
        for side in ("left", "right"):
            hand = f"{side}.hand"
            site = u.data.site(side + "_hand").xpos
            sites[hand] = dict(position_m=site.tolist(), site=side + "_hand")
            self._nodes[hand]["state"]["position_m"] = (rotation.T @ (site - origin)).tolist()
            self._nodes[side + ".foot"]["state"]["contact"] = support in (side, "both")
        if self.task == "stand":
            for path in self.controller.fingers:
                self._nodes[path]["state"]["fraction"] = self.controller.closure(path)
            for path, pad in self.pads.items():
                hand = pad.side + ".hand"
                self._nodes[hand]["state"]["orientation_xyzw"] = pad.orientation(rotation)
                xyz = pad.position()
                sites[path] = dict(position_m=xyz.tolist(), site=pad.name)
                offset = xyz - np.array(sites[hand]["position_m"])
                self._nodes[path]["state"]["position_m"] = (pad.frame().T @ offset).tolist()
        objects = {}
        if episode.goal is not None:
            objects["goal"] = dict(role="target", position_m=episode.goal.tolist())
        if episode.box is not None:
            objects["box"] = dict(role="object", position_m=episode.box.tolist())
        self._scene = dict(
            frame="world", tick_ms=20, tick=episode.ticks,
            remaining_ms=(episode.limit - episode.ticks) * 20 if not episode.done else 0,
            body_origin_m=origin.tolist(), body_yaw_rad=float(np.arctan2(rotation[1, 0], rotation[0, 0])),
            head_height_m=float(u.robot.head_height()), sites=sites, objects=objects,
        )
        if self.profile == SCENE_PROFILE:
            self._tree["scene"] = self._scene

    def scene(self):
        """Also give 0.1 planners the identical external sensor measurements."""
        from copy import deepcopy
        return deepcopy(self._scene)

    def _preflight(self, program, planned_ms):
        if self.profile == PROFILE:  # The 0.1 tree lacks the private scene clock.
            check_clock(program, planned_ms, self._scene)
        for action in program["steps"][0].get("do", []):
            self._plan(action, 0)

    def _plan(self, action, step):
        op, path = action["op"], action["target"]
        side = path.split(".")[0]
        cap = self._nodes[path]["actions"][op]
        start = np.array(self._scene["sites"][side + ".hand"]["position_m"]) if side != "body" else None
        if op == "move":
            delta = np.array(DIRECTIONS[action["direction"]]) * action["distance_m"]
            if path in self.pads:
                pad = self.pads[path]
                frame, point = pad.frame(), pad.position()
                displacement = frame @ delta
                pad.check(self.controller, self.episode, displacement, step)
                return dict(op=op, side=side, start=point, target=point + displacement, cap=cap, action=action,
                            rotation=frame, delta=delta, pad=pad, anchor=start)
            rotation = backend.horizontal_frame(self.u)
            target = start + rotation @ delta
            if self.task != "stand":
                if np.any(target < self.controller.low) or np.any(target > self.controller.high):
                    raise RCLError("UNREACHABLE", "Relative endpoint outside policy workspace",
                                   step=step, target=path)
        elif op == "path":
            target = np.array(action["points"][-1]["position_m"])
        elif op == "reach":
            target = np.array(self._scene["objects"][action["ref"]]["position_m"]
                              if "ref" in action else action["position_m"])
        elif op == "curl":
            start = self.controller.closure(path)
            target = action["fraction"]
        else:
            target = cap["min_head_m"]
        plan = dict(op=op, side=side, start=start, target=target, cap=cap, action=action)
        if op == "move":
            plan.update(rotation=rotation, delta=delta)
        return plan

    def _tick(self, plans, i):
        c = self.controller
        if self.task == "stand":
            for hold in self._pad_holds:
                pad = hold["pad"]
                c.targets[pad.side] = hold["anchor"]
                pad.servo(c, pad.guide(c, hold, hold["start"]))
            for p in plans:
                f = min(1.0, (i + 1) * 20 / (p["action"]["ms"] * 0.7))
                if "pad" in p:
                    c.targets[p["side"]] = p["anchor"]
                    progress = min(1.0, (i + 1) * 20 / (p["action"]["ms"] * 0.65))
                    goal = p["start"] + progress * (p["target"] - p["start"])
                    p["pad"].servo(c, p["pad"].guide(c, p, goal))
                elif p["op"] == "move":
                    c.targets[p["side"]] = p["start"] + f * (p["target"] - p["start"])
                elif p["op"] == "curl":
                    c.curl(p["action"]["target"], p["start"] + f * (p["target"] - p["start"]))
            command = c.command()
        else:
            target = c.target
            if plans:
                p = plans[0]  # Whole-body policy owns the root lock.
                if self.two_hands:
                    c.side = p["side"]
                target = p["target"]
                if p["action"].get("mode") == "linear":
                    f = (i + 1) * 20 / p["action"]["ms"]
                    target = p["start"] + f * (target - p["start"])
            command = c.command(target)
        self.episode.update(self.u, *self.env.step(command))
        if self.on_tick is not None:
            self.on_tick(self, plans)

    def _execute_step(self, step, group, result):
        if self.episode.done:
            raise RCLError("EPISODE_ENDED", "No more steps permitted", step=step)
        plans = [self._plan(a, step) for a in group.get("do", [])]
        if plans and plans[0]["op"] == "path":
            return self._execute_path(step, plans[0], result)
        duration = max((p["action"]["ms"] for p in plans), default=group.get("wait_ms"))
        standing = 0
        stream = self._stream_moves(group.get("do", []))
        superseded = False
        self._admit_group(step, result)
        if plans:
            self._pad_holds.clear()
            if self._holding_hands:
                self.controller.held_rotations.clear()
            self._holding_hands = False
        elif (self.hold_hands or self.hold_hand_poses) and not self._holding_hands:
            # Keep one measured reference through consecutive waits. A later
            # move takes over its own arm. Never write the physics state.
            self.controller.hold_hands(rotation=self.hold_hand_poses)
            self._holding_hands = True
        for i in range(duration // 20):
            if i and stream and self._instruction_changed():
                superseded = True
                break
            self._tick(plans, i)
            result["elapsed_ms"] += 20
            if plans and plans[0]["op"] == "stand":
                cap = plans[0]["cap"]
                upright = (self.u.robot.head_height() >= cap["min_head_m"]
                           and self.u.robot.torso_upright() >= cap["min_upright"]
                           and self.episode.support(self.u) == "both")
                standing = standing + 20 if upright else 0
            if self.episode.done:
                break
        self._refresh()
        interrupted = superseded or (i + 1) * 20 < duration
        for plan in plans:
            result["reports"].append(self._report(plan, step, standing, interrupted))
        if superseded or (self.hold_pads and not interrupted and plans and
                          all("pad" in p and p["action"]["ms"] == duration for p in plans)):
            # Subsequent waits hold the last measured position. Never
            # continue the old interpolation or restore simulator state.
            for plan in plans:
                pad = plan["pad"]
                self._pad_holds.append(dict(pad=pad, start=pad.position(), rotation=pad.frame(),
                                            anchor=self.u.data.site(pad.side + "_hand").xpos.copy()))
        if superseded:
            result["status"] = "interrupted"
            raise RCLError("STALE", "Instruction changed during movement", step=step)
        if interrupted:
            raise RCLError("EPISODE_ENDED", "Environment ended during this step", step=step)

    def _execute_path(self, step, plan, result):
        # Re-anchor each line at its measured start. Only the last point has
        # endpoint semantics. Each via point has a separate deviation limit.
        measurements = []
        points = plan["action"]["points"]
        hand = self.u.robot.left_hand_position if plan["side"] == "left" else self.u.robot.right_hand_position
        stopped = None
        for index, point in enumerate(points):
            start = hand().copy()
            end = np.array(point["position_m"])
            count = point["ms"] // 20
            for i in range(count):
                intermediate = start + ((i + 1) / count) * (end - start)
                self._tick([{**plan, "target": intermediate, "index": index}], i)
                result["elapsed_ms"] += 20
                if self.episode.done:
                    break
            actual = hand().copy()
            error = float(np.linalg.norm(actual - end))
            measurements.append(dict(index=index, actual_m=actual.tolist(),
                                     error_m=error, elapsed_ms=(i + 1) * 20))
            if self.episode.done and (i+1 < count or index+1 < len(points)):
                stopped = RCLError("EPISODE_ENDED", "Environment ended during path",
                                   step=step, point=index)
                break
            if index+1 < len(points) and error > plan["cap"]["max_via_error_m"]:
                stopped = RCLError("PATH_DEVIATION", "Missed via point", step=step, point=index)
                break
        self._refresh()
        report = self._report(plan, step, 0, stopped is not None)
        report["measurements"] = measurements
        if stopped and stopped.detail["code"] == "PATH_DEVIATION":
            report["status"] = "failed"
        result["reports"].append(report)
        if stopped:
            raise stopped

    def _report(self, p, step, standing, interrupted):
        a, op, cap = p["action"], p["op"], p["cap"]
        if op == "stand":
            goal, actual, unit = cap["settle_ms"], standing, "ms"
            error, tolerance = max(0, goal - actual), 0
        elif op == "curl":
            goal, actual, unit = p["target"], self.controller.closure(a["target"]), "fraction"
            error, tolerance = abs(actual - goal), cap["tolerance_fraction"]
        else:
            xyz = np.array(self._scene["sites"][a["target"]]["position_m"])
            if op == "move":
                goal, actual = p["delta"], p["rotation"].T @ (xyz - p["start"])
            else:
                goal, actual = p["target"], xyz
            error = float(np.linalg.norm(actual - goal))
            goal, actual = goal.tolist(), actual.tolist()
            unit, tolerance = "m", cap["tolerance_m"]
        status = "succeeded" if error <= tolerance and not interrupted else "failed"
        if interrupted and self.profile == SCENE_PROFILE:
            status = "interrupted"
        return dict(step=step, action=a, goal=goal, actual=actual, unit=unit,
                    error=error, tolerance=tolerance, status=status)

    def _annotate(self, result):
        if (self.profile == SCENE_PROFILE and result["status"] == "failed"
                and result["error"]["code"] == "EPISODE_ENDED"):
            result["status"] = "interrupted"
        result["episode"] = self.episode.summary()
