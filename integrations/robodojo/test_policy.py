"""Optional X5 protocol tests. Run from the repository with the policy Python."""

import asyncio
import os
import sys
import unittest
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from rcl import RCLError, dual
from rcl.conformance import check_tree

from .policy.RCL import features, motion
from .policy.RCL.network import basis, coefficients
from .policy.RUA import agent

ROOT = Path(__file__).resolve().parents[2]
DOJO = Path(os.getenv("RCL_DOJO", ROOT/".external/RoboDojo")).resolve()
WEIGHTS = DOJO/"XPolicyLab/policy/RCL/checkpoints/RoboDojo-rcl1-arx_x5-ee-0"
ROWS = np.array([[-.3, -.2, 1, 1, 0, 0, 0, .4], [.3, -.2, 1, 1, 0, 0, 0, .7]])
IMAGES = {"cam_head": np.full((48, 64, 3), 96, np.uint8)}


class ProgramTests(unittest.TestCase):
    def setUp(self):
        self.start = agent.state_from_rows(ROWS)
        self.tree = agent.capabilities(self.start)
        self.operator = SimpleNamespace(generate=lambda chat: SimpleNamespace(
            raw="left.tool.move_mm(forward,60).left.gripper.curl_pct(30)"))

    def test_axes_and_units(self):
        check_tree(self.tree)
        np.testing.assert_allclose(agent.as_array(self.start), ROWS.ravel(), atol=1e-7)
        full, _ = agent.preflight(self.operator.generate([]).raw, self.tree)
        path = dual.plan(full, self.tree)
        self.assertEqual(len(path), 40)
        np.testing.assert_allclose(path[19]["left"]["position_m"], [-.3, -.14, 1])
        self.assertEqual(path[19]["left"]["fraction"], .6)
        self.assertEqual(path[-1]["left"]["fraction"], .3)
        self.assertEqual(path[-1]["right"], self.start["right"])

    def test_undeclared_target_bad_pose_or_excess_speed(self):
        for bad in ["move_mm(up,20)", "left.tool.reach(hidden)", "right.tool.reach_mm(950,300,0)",
                    "parallel(left.tool.move_mm(up,30),left.tool.move_mm(up,40))"]:
            with self.subTest(bad=bad), self.assertRaises(RCLError):
                agent.preflight(bad, self.tree)
        zero = ROWS.copy()
        zero[:, 3:7] = 0
        for invalid in [zero, ROWS[0], ROWS*np.nan]:
            with self.assertRaises(ValueError):
                agent.state_from_rows(invalid)

    def test_abort_on_missed_group_and_fresh_input(self):
        ep = agent.Episode()
        ep.observe(self.start, "Translate, then close", IMAGES)
        ep.plan_next(self.operator)
        self.assertEqual((len(ep.pending), len(ep.queue)), (20, 1))
        ep.pending.clear()
        # No observed motion. Replan from feedback, never send the old close.
        seen = []

        def consult(inputs):
            seen.append(inputs[-1]["content"][-1]["text"])
            return SimpleNamespace(raw="wait_ms(320)")

        ep.observe(self.start, "Translate, then close", IMAGES)
        ep.plan_next(SimpleNamespace(generate=consult))
        self.assertIn('"within_reference":false', seen[0])
        self.assertFalse(ep.queue)
        self.assertEqual(len(ep.pending), 8)
        np.testing.assert_allclose(ep.pending[-1], ROWS.ravel(), atol=1e-7)

    def test_changed_inputs_cancel_a_partial_group_and_the_unstarted_close(self):
        for detail, views in [("", IMAGES), ("Translate", {}), ("Wait", IMAGES)]:
            with self.subTest(detail=detail):
                ep = agent.Episode()
                ep.observe(self.start, "Translate", IMAGES)
                ep.plan_next(self.operator)
                for _ in range(8):
                    sent = ep.pending.popleft()
                current = agent.state_from_rows(sent.reshape(2, 8))
                ep.observe(current, detail, views)
                wait = SimpleNamespace(generate=lambda _: SimpleNamespace(raw="wait_ms(320)"))
                ep.plan_next(wait if detail and views else None)
                self.assertFalse(ep.queue)
                np.testing.assert_allclose(list(ep.pending), [sent]*8, atol=1e-7)
                self.assertNotIn("within_reference", ep.memory[-1])
                self.assertEqual(ep.memory[-1]["interrupted"]["queued_groups"], 1)
                self.assertEqual(ep.memory[-1]["interrupted"]["pending_ticks"], 12)

    def test_an_intervening_gap_cancels_even_if_the_same_request_returns(self):
        ep = agent.Episode()
        ep.observe(self.start, "Translate", IMAGES)
        ep.plan_next(self.operator)
        ep.pending.clear()
        end = ep.last[0]
        ep.observe(end, "Translate", {})
        ep.observe(end, "Translate", IMAGES)
        ep.plan_next(SimpleNamespace(generate=lambda _: SimpleNamespace(raw="wait_ms(320)")))
        self.assertEqual(ep.source, "wait_ms(320)")
        self.assertEqual(len(ep.pending), 8)
        self.assertNotIn("within_reference", ep.memory[-1])
        np.testing.assert_allclose(ep.pending[-1], agent.as_array(end), atol=1e-7)

    def test_deliberate_wait_requires_fresh_code_and_a_hold_at_every_tick(self):
        from .revise import TAIL, grade

        pose = agent.as_array(self.start)
        steps = [(pose, pose, pose)]*TAIL
        wanted = "wait_ms(800)"
        wait = {"tick": 7, "reply": {"raw": wanted}}
        self.assertTrue(grade(steps, wanted, [wait], 7)["passed"])
        for replies in ([], [wait, wait], [dict(wait, tick=8)], [dict(wait, reply={"raw": ""})],
                        [dict(wait, reply={"raw": "wait_ms(320)"})],
                        [dict(wait, reply={"raw": wanted+".left.gripper.curl_pct(70)"})]):
            with self.subTest(replies=replies):
                self.assertFalse(grade(steps, wanted, replies, 7)["passed"])
        # Return exactly to the right endpoint after one stale command and a
        # different measurement on the arm that should remain still.
        stale = pose.copy()
        stale[0] += .002
        other = pose.copy()
        other[8] += .018
        steps[4] = pose, stale, other
        scored = grade(steps, wanted, [wait], 7)
        self.assertEqual(scored["wrong_ticks"], [11])
        self.assertFalse(scored["checks"]["tracking"])
        self.assertFalse(scored["passed"])

    def test_interrupted_targets_are_local_measured_points(self):
        import json

        from .origin_view import Origins

        ep = Origins("references")
        ep.observe(deepcopy(self.start), "Go", IMAGES)
        ep.plan_next(self.operator)
        before = agent.state_from_rows(ep.pending.popleft().reshape(2, 8))
        ep.observe(before, "Return", IMAGES)
        tree = ep.observation_tree()
        check_tree(tree)
        refs = tree["scene"]["objects"]
        self.assertEqual(set(refs), {"left_start"})
        self.assertEqual(refs["left_start"]["position_m"], self.start["left"]["position_m"])
        self.assertNotEqual(refs["left_start"]["position_m"], before["left"]["position_m"])
        self.assertFalse(Origins("references").origins)
        info = json.loads(ep.messages(tree)[1]["content"][-1]["text"])
        self.assertEqual(info["interrupted_group_start_world_mm"]["left_start"], [-300, -200, 1000])
        self.assertIn("left.tool.reach(id)", info["calls_default_ms"])
        self.assertNotIn("right.tool.reach(id)", info["calls_default_ms"])
        ep.plan_next(SimpleNamespace(generate=lambda _: SimpleNamespace(raw="left.tool.reach(left_start)")))
        np.testing.assert_allclose(ep.pending[-1], ROWS.ravel(), atol=1e-6)
        ep.observe(before, "Return", {})
        ep.observe(before, "Continue", IMAGES)
        self.assertFalse(ep.origins)
        with self.assertRaises(RCLError):
            agent.preflight("left.tool.reach(left_start)", ep.observation_tree())

    def test_anchor_view_uses_only_sensor_data_and_the_enabled_interface(self):
        import json

        from .anchor_view import VIEWS, Anchored
        from .origin_view import Origins

        def packet(view, detail):
            ep = Anchored(view) if view else Origins("references")
            ep.observe(deepcopy(self.start), "Go", IMAGES)
            ep.plan_next(self.operator)
            ep.observe(agent.state_from_rows(ep.pending.popleft().reshape(2, 8)), detail, IMAGES)
            tree = ep.observation_tree()
            check_tree(tree)
            info = json.loads(ep.messages(tree)[1]["content"][-1]["text"])
            self.assertEqual(info.pop("instruction"), detail)
            return ep, tree, info

        self.assertEqual(packet(None, "Go back")[2], packet("references", "Go back")[2])
        for view in VIEWS:
            ep, tree, info = packet(view, "Move up")
            self.assertEqual(info, packet(view, "回到起点")[2])
            samples = [v for k, v in info.items() if k.startswith("examples_only")]
            self.assertEqual(len(samples), int(view in ("examples", "combined")))
            for sample in samples:
                self.assertEqual(set(sample), {"left"})
                self.assertEqual(len(sample["left"]), 3)
                for source in sample["left"].values():
                    agent.preflight(source, tree)
            names = info["calls_default_ms"]
            self.assertNotIn("right.tool.move_from_mm(id,direction,distance)", names)
            self.assertEqual("left.tool.move_from_mm(id,direction,distance)" in names,
                             view in ("directional", "combined"))
            ep.observe(deepcopy(self.start), "Other", IMAGES)
            with self.assertRaises(RCLError):
                agent.preflight("left.tool.move_from_mm(left_start,up,10)", ep.observation_tree())

    def test_start_of_second_group_is_the_latest_reading(self):
        from .origin_view import Origins

        ep = Origins("coordinates")
        ep.observe(deepcopy(self.start), "Go", IMAGES)
        program = "left.tool.move_mm(up,40).left.tool.move_mm(right,55)"
        operator = SimpleNamespace(generate=lambda _: SimpleNamespace(raw=program))
        ep.plan_next(operator)
        measured = deepcopy(ep.last[0])
        measured["left"]["position_m"][2] -= .003
        ep.pending.clear()
        ep.observe(measured, "Go", IMAGES)
        ep.plan_next(operator)
        ep.observe(agent.state_from_rows(ep.pending.popleft().reshape(2, 8)), "Back", IMAGES)
        self.assertAlmostEqual(ep.origins["left"][2], 1.037)
        self.assertFalse(ep.observation_tree()["scene"]["objects"])
        ep.observe(measured, "Other", IMAGES)
        self.assertFalse(ep.origins)

    def test_invalid_input_and_no_detail_hold(self):
        ep = agent.Episode()
        ep.observe(self.start, "", IMAGES)
        ep.plan_next(None)
        self.assertEqual(len(ep.pending), 8)
        self.assertIsNone(ep.source)
        ep.pending.clear()
        ep.observe(self.start, "Operate", IMAGES)
        ep.plan_next(SimpleNamespace(generate=lambda chat: SimpleNamespace(raw="curl_pct(20)")))
        self.assertIn("rejected", ep.memory[-1])
        self.assertIsNone(ep.last)
        np.testing.assert_allclose(ep.pending[0], ROWS.ravel(), atol=1e-7)

    def test_feedback_completes_first_group_before_second(self):
        ep = agent.Episode()
        ep.observe(self.start, "Operate", IMAGES)
        ep.plan_next(self.operator)
        ep.pending.clear()
        current = deepcopy(ep.last[0])
        ep.observe(current, "Operate", IMAGES)
        ep.plan_next(None)
        self.assertTrue(ep.memory[-1]["within_reference"])
        self.assertEqual(len(ep.pending), 20)
        self.assertAlmostEqual(ep.pending[-1][7], .7)
        self.assertEqual(len(ep.queue), 0)


class MotionTests(unittest.TestCase):
    def test_straight_path_and_quaternion_sign(self):
        path = np.repeat(ROWS[None], 9, axis=0)
        path[:, 0, 0] += np.linspace(0, .08, 9)
        path[1::2, :, 3:7] *= -1
        self.assertEqual(motion.compress(path[None]), [[8]])
        _, actual = motion.execute_plan(path, [8])
        self.assertTrue((motion.errors(actual, path[1:]) <= motion.BUDGET).all())

    def test_every_intermediate_tick_and_both_arms_count(self):
        rng = np.random.default_rng(805)
        starts = np.repeat(ROWS[None], 20, axis=0)
        paths = motion.trajectory(starts, rng.normal(size=(20, 8, 2, 7))*0.03)
        for path, indices in zip(paths, motion.compress(paths)):
            self.assertEqual(indices[-1], 8)
            source, actual = motion.execute_plan(path, indices)
            self.assertEqual(source.count(".parallel("), len(indices))
            self.assertTrue((motion.errors(actual, path[1:]) <= motion.BUDGET).all())
        with self.assertRaises(ValueError):
            motion.source_for(paths[0], [1, 5])

    def test_minimum_knots_against_all_partitions(self):
        # Exhaust 128 partitions for one short smooth path with a mid-path excursion.
        from itertools import combinations
        path = np.repeat(ROWS[None], 9, axis=0)
        path[4, 1, 7] -= .05
        path[:, 0, 2] += np.sin(np.arange(9))*.0025
        best, = motion.compress(path[None])
        lengths = []
        for size in range(8):
            for indices in combinations(range(1, 8), size):
                result = []
                prev = 0
                for i in (*indices, 8):
                    for j in range(prev+1, i+1):
                        result.append(motion.blend(path[prev], path[i], (j-prev)/(i-prev)))
                    prev = i
                if np.all(motion.errors(np.array(result), path[1:]) <= motion.EDGE_LIMITS):
                    lengths.append(size+1)
        self.assertEqual(len(best), min(lengths))

    def test_dyadic_reconstruction_and_no_lookahead(self):
        rng = np.random.default_rng(12)
        y = rng.normal(size=(3, 8, 2, 7)).astype(np.float32)
        hats, scale = basis()
        reconstructed = np.einsum("tk,bkad->btad", hats, coefficients(y)*scale[:, None])
        np.testing.assert_allclose(y, reconstructed, atol=1e-6)
        state = np.repeat(ROWS[None], 80, axis=0)
        state[21:, :, :3] += 1
        np.testing.assert_array_equal(features.proprioception(state, [20]),
                                      features.proprioception(state[:21], [20]))


@unittest.skipUnless((DOJO/"XPolicyLab/model_template.py").exists(), "Set up XPolicyLab first")
class BridgeTests(unittest.TestCase):
    def setUp(self):
        sys.path.insert(0, str(DOJO))
        self.addCleanup(sys.path.remove, str(DOJO))
        from XPolicyLab.utils.process_data import (
            get_robot_action_dim_info,
            unpack_robot_state,
        )
        self.info = get_robot_action_dim_info("arx_x5")
        self.cfg = {"env_cfg_type": "arx_x5", "action_type": "ee", "model_path": str(DOJO)}
        self.obs = []
        for idx in [5, 2]:
            rows = ROWS.copy()
            rows[0, 0] += idx/100
            self.obs.append({"env_idx": idx, "state": unpack_robot_state(rows.ravel(), "ee", self.info),
                             "vision": {"cam_head": {"color": IMAGES["cam_head"]}},
                             "extra_info": {"detailed_instruction": "Move up"},
                             "instruction": "ignore", "task_id": "private", "seed": 17})

    def test_ee_schema_preserves_dimensions_and_rejects_conflicts(self):
        from .policy.RUA import deploy
        env = SimpleNamespace(robot_action_dim_info=self.info, deploy_cfg={"port": 1234})
        view = deploy._validation_env(env)
        self.assertEqual(view.action_type, "ee")
        self.assertIs(view.robot_action_dim_info, self.info)
        self.assertEqual(env.deploy_cfg, {"port": 1234})
        self.assertFalse(hasattr(env, "action_type"))
        bad = dict(self.obs[0]["state"], left_ee_pose=[0, 1])
        with self.assertRaises(ValueError):
            deploy.validate_action_chunk([bad], view)
        env.deploy_cfg["action_type"] = "joint"
        with self.assertRaisesRegex(ValueError, "end-effector"):
            deploy._validation_env(env)

    def test_deploy_interrupts_a_chunk_and_uses_the_observed_hold(self):
        from .policy.RUA import deploy
        from .policy.RUA import model as rua
        with patch.object(rua, "Operator") as factory:
            factory.return_value.generate.side_effect = [
                SimpleNamespace(raw="left.tool.move_mm(up,80).left.gripper.curl_pct(30)"),
                SimpleNamespace(raw="wait_ms(320)"),
            ]
            model = rua.Model(self.cfg)
            seen = []
            steps = []

            def call(func_name, obs=None):
                if func_name == "get_action":
                    seen.append(len(steps))
                method = getattr(model, func_name)
                return method() if obs is None else method(obs)

            def read():
                obs = deepcopy(self.obs[0])
                if steps:
                    obs["state"] = deepcopy(steps[-1])
                if len(steps) == 1:
                    obs["extra_info"]["detailed_instruction"] = " Move up "
                    obs["vision"]["cam_head"]["color"].fill(88)
                if len(steps) == 2:
                    obs["vision"].clear()
                if len(steps) >= 3:
                    obs["extra_info"]["detailed_instruction"] = "Wait here"
                return obs

            env = SimpleNamespace(is_episode_end=lambda: len(steps) == 10, get_obs=read,
                                  take_action=steps.append, robot_action_dim_info=self.info, deploy_cfg={})
            deploy.eval_one_episode(env, SimpleNamespace(call=call))
            self.assertEqual(seen, [0, 2, 3])
            self.assertAlmostEqual(steps[1]["left_ee_pose"][2], 1.008, places=6)
            for step in steps[2:]:
                for key in steps[1]:
                    np.testing.assert_allclose(step[key], steps[1][key], atol=1e-7)
            self.assertEqual(factory.return_value.generate.call_count, 2)

    def test_deploy_refills_only_changed_or_empty_slots_under_a_changing_mask(self):
        from .policy.RUA import deploy
        from .policy.RUA import model as rua
        with patch.object(rua, "Operator") as factory:
            factory.return_value.generate.return_value = SimpleNamespace(raw="left.tool.move_mm(up,80)")
            model = rua.Model(self.cfg)
            filled, steps = [], {2: [], 5: []}
            def n():
                return len(steps[2])

            def call(func_name, obs=None):
                if func_name == "get_action_batch":
                    filled.append((n(), list(obs)))
                method = getattr(model, func_name)
                return method() if obs is None else method(obs)

            def read(ids):
                observations = []
                for idx in reversed(ids):
                    obs = deepcopy(self.obs[0 if idx == 5 else 1])
                    if steps[idx]:
                        obs["state"] = deepcopy(steps[idx][-1])
                    if idx == 5 and n() >= 3:
                        obs["extra_info"].clear()
                    observations.append(obs)
                return observations

            def advance(actions, ids):
                for idx, action in zip(ids, actions, strict=True):
                    steps[idx].append(action)

            env = SimpleNamespace(is_episode_end=lambda: n() == 18,
                                  get_running_env_idx_list=lambda: [2] if n() >= 12 else [5, 2],
                                  get_obs_batch=read, take_action_batch=advance,
                                  robot_action_dim_info=self.info, deploy_cfg={})
            deploy.eval_one_episode_batch(env, SimpleNamespace(call=call))
            self.assertEqual(filled, [(0, [5, 2]), (3, [5]), (8, [2]), (11, [5]), (16, [2])])
            for idx in (2, 5):
                expected = 1 + .004*np.minimum(np.arange(1, len(steps[idx])+1), 3 if idx == 5 else 18)
                np.testing.assert_allclose([s["left_ee_pose"][2] for s in steps[idx]], expected, atol=1e-7)
            self.assertEqual(factory.return_value.generate.call_count, 2)

    def test_index_aliases_cannot_select_a_different_episode(self):
        from .policy.RUA import model as rua
        with patch.object(rua, "Operator") as factory:
            model = rua.Model(self.cfg)
            model.update_obs(dict(self.obs[1], env_idx=np.int64(2)))
            before = model.slots[2].detail
            for invalid in (False, True, 2.0, 2.75, -1, "2", np.bool_(True), None):
                other = dict(self.obs[0], env_idx=invalid, extra_info={"detailed_instruction": "Lower"})
                for method, argument in (
                    (model.update_obs, other), (model.update_obs_batch, [self.obs[0], other]),
                    (model.get_action_batch, [invalid]),
                ):
                    with self.subTest(invalid=invalid, method=method.__name__), self.assertRaises(ValueError):
                        method(argument)
                self.assertIsNone(model.current)
                with self.assertRaises(ValueError):
                    model.get_action()
                self.assertEqual(set(model.slots), {2})
                self.assertEqual(model.slots[2].detail, before)
            factory.return_value.generate.assert_not_called()

    def test_incomplete_sample_cannot_update_earlier_members_of_a_batch(self):
        from .policy.RUA import model as rua
        with patch.object(rua, "Operator"):
            model = rua.Model(self.cfg)
            model.update_obs(self.obs[1])
            bad = deepcopy(self.obs[0])
            bad["vision"]["cam_head"]["color"] = np.zeros((8, 8))
            changed = dict(self.obs[1], extra_info={"detailed_instruction": "Stop"})
            with self.assertRaisesRegex(ValueError, "RGB"):
                model.update_obs_batch([changed, bad])
            with self.assertRaisesRegex(ValueError, "RGB"):
                model.update_obs(bad)
            self.assertIsNone(model.current)
            with self.assertRaises(ValueError):
                model.get_action()
            self.assertEqual(set(model.slots), {2})
            self.assertEqual(model.slots[2].detail, "Move up")
            model.update_obs(self.obs[1])
            self.assertEqual(model.current, 2)

    def test_client_rejects_aliased_indices_before_sending_observations(self):
        from .policy.RUA import deploy
        calls = []
        client = SimpleNamespace(call=lambda func_name, obs=None: calls.append(func_name))
        for active, indices in (([5.1], [5]), ([5], ["5"]), ([5, 5], [5, 5])):
            calls.clear()
            env = SimpleNamespace(is_episode_end=lambda: False, get_running_env_idx_list=lambda a=active: a,
                                  get_obs_batch=lambda ids, rows=indices: [{"env_idx": i} for i in rows])
            with self.subTest(active=active, indices=indices), self.assertRaises(ValueError):
                deploy.eval_one_episode_batch(env, client)
            self.assertEqual(calls, ["reset"])
        with self.assertRaisesRegex(ValueError, "index"):
            deploy.eval_one_episode(SimpleNamespace(is_episode_end=lambda: False,
                                                    get_obs=lambda: {"env_idx": False}), client)
        self.assertEqual(calls, ["reset", "reset"])

    def test_deploy_never_resumes_a_completed_slot_without_reset(self):
        from .policy.RUA import deploy
        from .policy.RUA import model as rua
        with patch.object(rua, "Operator") as factory:
            factory.return_value.generate.return_value = SimpleNamespace(raw="left.tool.move_mm(up,80)")
            model = rua.Model(self.cfg)
            steps = []

            def call(func_name, obs=None):
                method = getattr(model, func_name)
                return method() if obs is None else method(obs)

            def watch(ids):
                return [deepcopy(obs) for obs in self.obs if obs["env_idx"] in ids]

            active = [[5, 2], [2], [2, 5]]
            env = SimpleNamespace(is_episode_end=lambda: len(steps) == len(active),
                                  get_running_env_idx_list=lambda: active[len(steps)],
                                  get_obs_batch=watch,
                                  take_action_batch=lambda actions, ids: steps.append(ids))
            with self.assertRaisesRegex(ValueError, "reset"):
                deploy.eval_one_episode_batch(env, SimpleNamespace(call=call))
            self.assertEqual(steps, active[:2])

    def test_order_active_mask_and_reset(self):
        from XPolicyLab.utils.action_chunks import validate_action_batch

        from .policy.RUA import model as rua
        with patch.object(rua, "Operator") as factory:
            proxy = factory.return_value
            proxy.generate.return_value = SimpleNamespace(raw="left.tool.move_mm(up,40)")
            model = rua.Model(self.cfg)
            model.update_obs_batch(self.obs)
            batch = model.get_action_batch([2, 5])
            self.assertEqual(validate_action_batch(batch, 2), 8)
            self.assertAlmostEqual(batch[0][-1]["left_ee_pose"][0], -.28)
            self.assertAlmostEqual(batch[1][-1]["left_ee_pose"][0], -.25)
            self.assertNotIn("private", str(proxy.generate.call_args))
            self.assertNotIn("ignore", str(proxy.generate.call_args))
            model.get_action_batch([2])
            self.assertEqual([len(model.slots[k].pending) for k in [2, 5]], [4, 12])
            self.assertEqual(proxy.generate.call_count, 2)
            with self.assertRaises(ValueError):
                model.get_action_batch([5, 5])
            with self.assertRaises(ValueError):
                model.update_obs_batch([self.obs[0], self.obs[0]])
            model.reset()
            self.assertEqual(model.slots, {})

    def test_mid_chunk_withdrawal_over_websocket(self):
        sys.path.insert(0, str(DOJO / "XPolicyLab"))
        self.addCleanup(sys.path.remove, str(DOJO / "XPolicyLab"))
        from client_server.ws.model_client import WsModelClient
        from client_server.ws.model_server import PolicyServer, PolicyServerConfig
        from XPolicyLab.utils.process_data import encode_image_bit

        from .policy.RUA import deploy
        from .policy.RUA import model as rua

        def play(url, encoded):
            steps = {2: [], 5: []}

            def observe(ids):
                obs = deepcopy(self.obs)
                for row in obs:
                    idx = row["env_idx"]
                    if steps[idx]:
                        row["state"] = steps[idx][-1]
                    if idx == 5 and len(steps[idx]) >= 5:
                        row["extra_info"]["detailed_instruction"] = ""
                    if encoded:
                        frame = row["vision"]["cam_head"]
                        jpeg = encode_image_bit(frame["color"])
                        frame["color"] = jpeg if idx == 2 else np.frombuffer(jpeg, np.uint8)
                return obs

            def apply(actions, ids):
                for idx, action in zip(ids, actions, strict=True):
                    steps[idx].append(action)

            env = SimpleNamespace(is_episode_end=lambda: len(steps[2]) == 12,
                                  get_running_env_idx_list=lambda: [2, 5],
                                  get_obs_batch=observe, take_action_batch=apply)
            client = WsModelClient(url=url, evaluation_id="local", trial_id="x5-"+str(int(encoded)),
                                   request_timeout_s=5, close_timeout_s=2)
            try:
                deploy.eval_one_episode_batch(env, client)
            finally:
                client.close()
            for idx, limit in ((2, 12), (5, 5)):
                np.testing.assert_allclose([s["left_ee_pose"][2] for s in steps[idx]],
                                           1 + .004*np.minimum(np.arange(1, 13), limit), atol=1e-7)

        async def exercise(model):
            server = PolicyServer(model, PolicyServerConfig(host="127.0.0.1", port=0))
            await server.start()
            try:
                for encoded in (False, True):
                    await asyncio.wait_for(asyncio.to_thread(play, server.url, encoded), timeout=35)
            finally:
                await server.stop()

        with patch.object(rua, "Operator") as factory:
            factory.return_value.generate.return_value = SimpleNamespace(raw="left.tool.move_mm(up,80)")
            asyncio.run(exercise(rua.Model(self.cfg)))
            self.assertEqual(factory.return_value.generate.call_count, 4)

    @unittest.skipUnless((WEIGHTS/"weights.safetensors").is_file(), "Optional published control weights")
    def test_control_reversed_batch_matches_single(self):
        from XPolicyLab.utils.action_chunks import validate_action_batch

        from .policy.RCL.model import Model
        model = Model(dict(self.cfg, model_path=str(WEIGHTS)))
        model.update_obs_batch(self.obs)
        batch = model.get_action_batch([2, 5])
        self.assertEqual(validate_action_batch(batch, 2), 8)
        for i, obs in enumerate(reversed(self.obs)):
            model.reset()
            model.update_obs(obs)
            single = model.get_action()
            self.assertIn(".parallel(", model.last_programs[obs["env_idx"]])
            for a, b in zip(batch[i], single, strict=True):
                for key in a:
                    np.testing.assert_allclose(a[key], b[key], atol=1e-5)
        model.reset()
        self.assertFalse(model.history)
        self.assertFalse(model.last_programs)
