"""Replay the exact prompt, camera and unedited model batches through MCP stdio."""

import asyncio
import hashlib
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

from integrations.rua.contact.evidence import ROOT as ARCHIVES
from integrations.rua.contact.inference import rgb_digest
from integrations.rua.report import read

from .test_contract import ROOT
from .test_physics import ENABLED

READY = ENABLED and all(importlib.util.find_spec(n) for n in ("mcp", "PIL"))
HAS_FETCH = (ROOT/".venv-fetch/bin/python").exists()


@unittest.skipUnless(READY, "Install the simulator and MCP dependencies")
class ContactMCPTests(unittest.TestCase):
    @unittest.skipUnless(HAS_FETCH, "Install the tabletop dependencies")
    def test_correct_an_invalid_program_without_moving_on_the_first_try(self):
        from integrations.rua.contact import mcp_traces

        async def test():
            def reply(role, user, png):
                if user == "wait_remaining()":
                    raw = user
                elif "fields" not in json.loads(user):
                    raw = "tool.apply(transfer,@red,@blue,@blue,@red)"
                else:
                    choices, = json.loads(user)["fields"]
                    key, = [k for k, v in choices.items() if v == "tool.apply(transfer,@red,@blue,@red,@blue)"]
                    raw = f"select({key})"
                return dict(raw=raw, input_tokens=100, output_tokens=10, seconds=.1)

            with tempfile.TemporaryDirectory() as tmp:
                row = await mcp_traces.operate("retry-table-retry_select-match", Path(tmp), reply)
                _, info = mcp_traces.inspect(row)
                self.assertEqual((info["ticks"], info["executed"]), (210, 5))
                first, retry, _ = row["summary"]["turns"]
                self.assertEqual(first["result"]["legs"], [])
                self.assertEqual(retry["result"]["repair_source"], "tool.apply(transfer,@red,@blue,@red,@blue)")
                await mcp_traces.replay(row)
        asyncio.run(test())

    def test_correct_all_four_light_fields_in_one_answer_over_mcp(self):
        from integrations.rua.contact import mcp_traces

        async def test():
            answers = iter(("1 1000\n2 400", "1 red 1000", "select(2,3,2,1)", "wait_remaining()"))
            def reply(role, user, png):
                return dict(raw=next(answers), input_tokens=100, output_tokens=10, seconds=.1)

            with tempfile.TemporaryDirectory() as tmp:
                row = await mcp_traces.operate("retry-echo-retry_select-0", Path(tmp), reply)
                _, info = mcp_traces.inspect(row)
                self.assertEqual(info["ticks"], 1000)
                first, blocked, corrected, _ = row["summary"]["turns"]
                self.assertNotIn("receipt", blocked)
                self.assertEqual(first["receipt"]["after"], corrected["receipt"]["before"])
                self.assertEqual(corrected["bound"], "left.hand.press_ms(lever,1000,1000)")
                await mcp_traces.replay(row)
        asyncio.run(test())

    @unittest.skipUnless(HAS_FETCH, "Install the tabletop dependencies")
    def test_no_follow_up_until_acknowledged_release(self):
        from integrations.rua.contact import mcp_traces

        async def test():
            messages = []
            answers = iter(("tool.resume(stack)", "tool.transfer(@blue,base)", "tool.resume(swap)",
                            "wait_remaining()"))
            def reply(role, user, png):
                messages.append(user)
                return dict(raw=next(answers), input_tokens=100, output_tokens=10, seconds=.1)

            with tempfile.TemporaryDirectory() as tmp:
                row = await mcp_traces.operate("update-resume-46080-swap", Path(tmp), reply)
                _, info = mcp_traces.inspect(row)
                self.assertEqual((info["ticks"], info["executed"]), (210, 7))
                self.assertEqual(info["actions"], ["tool.pick(a)", "tool.place(base)", "tool.pick(b)",
                                                   "tool.place(home_a)", "tool.pick(a)", "tool.place(home_b)",
                                                   "wait_ms(1560)"])
                for raw in messages[:2]:
                    self.assertNotIn("latest_message", json.loads(raw))
                    self.assertNotIn("exchange", raw)
                self.assertIn("exchange", json.loads(messages[2])["latest_message"])
                self.assertEqual(messages[3], "wait_remaining()")
                self.assertFalse(row["summary"]["turns"][0]["result"]["legs"])
                await mcp_traces.replay(row)
        asyncio.run(test())

    def test_one_selector_program_binds_four_measured_continuations_over_mcp(self):
        from mcp import Client

        from examples.contact import operate, parameters
        from integrations.rua.switch import echo, numbered

        async def test():
            seed = 43520
            programs = set()
            for variant in echo.CHOICES:
                replies = iter(("1 1000 2 400", "1 first.right 2 second.left red 1000 blue 400", "wait_remaining()"))
                with tempfile.TemporaryDirectory() as tmp:
                    server = parameters("echo", "h1hand", seed, tmp, variant=variant)
                    async with Client(server) as client:
                        result = await operate(client, lambda *_: dict(raw=next(replies)), "echo",
                                               numbered.instruction(seed), execute=True, panel="slot_map")
                first, second, last = result["turns"]
                self.assertEqual((first["receipt"]["elapsed_ms"], last["receipt"]["status"]), (6800, "succeeded"))
                self.assertEqual(second["form"]["sources"]["first"]["snapshot"], first["receipt"]["before"])
                self.assertEqual(second["form"]["sources"]["second"]["snapshot"], first["receipt"]["after"])
                self.assertEqual(result["final_scene"]["tick"], 1000)
                expected = numbered.goals(seed, variant)[2:]
                self.assertEqual([r["action"]["hold_ms"] for r in second["receipt"]["reports"]], expected)
                programs.add(second["bound"])
            self.assertEqual(len(programs), 4)
        asyncio.run(test())

    def test_copyable_fields_are_confined_to_the_observation_after_the_change(self):
        from mcp import Client

        from examples.contact import operate, parameters
        from integrations.rua.switch import numbered

        async def test():
            seed = 43520
            answers = ("1 1000\n2 400", "1 first.right\n2 second.left\nred 1000\nblue 400", "wait_remaining()")
            commands = set()
            for mode in numbered.ROWS:
                prompts = []
                def reply(role, user, png):
                    prompts.append(user)
                    return dict(raw=answers[len(prompts)-1])

                with tempfile.TemporaryDirectory() as tmp:
                    server = parameters("echo", "h1hand", seed, tmp, variant=1)
                    async with Client(server) as client:
                        result = await operate(client, reply, "echo", numbered.instruction(seed),
                                               execute=True, panel=mode)
                self.assertNotIn("line_choices", prompts[0])
                options = json.loads(prompts[1])["switch_form"]["line_choices"]
                self.assertEqual(len(options), 4)
                self.assertEqual(options[0][0], "1 first.left" if mode == "map_rows" else "1 second.right")
                self.assertEqual(prompts[2], "wait_remaining()")
                decision = result["turns"][1]
                self.assertEqual(decision["form"]["line_choices"], options)
                commands.add(decision["bound"])
                self.assertEqual(result["final_scene"]["tick"], 1000)
            self.assertEqual(commands, {"left.hand.press_ms(lever,1000,400)"})
        asyncio.run(test())

    def test_press_form_is_explicit_and_rejects_extra_commands(self):
        from mcp import Client

        from examples.contact import operate, parameters
        from integrations.rua.switch import numbered
        seed = 43520
        answers = iter(["1 1000 2 400\nwait_remaining()", "1 1000 2 400", "1 400\n2 400"])

        def write(role, user, png):
            if user == "wait_remaining()":
                return dict(raw=user)
            fields = json.loads(user)
            scope = fields["switch_form"]
            self.assertEqual(scope, dict(call="left.hand.press_ms", switch="lever", positions=[1, 2],
                                         durations_ms=[400, 1000]))
            self.assertNotIn("available_calls", fields)
            return dict(raw=next(answers))

        async def test():
            with tempfile.TemporaryDirectory() as tmp:
                server = parameters("echo", "h1hand", seed, tmp, variant=0)
                async with Client(server) as client:
                    result = await operate(client, write, "echo", numbered.instruction(seed),
                                           execute=True, panel="slots_memory", out=Path(tmp)/"run")
                turns = result["turns"]
                self.assertEqual(turns[0]["check"]["status"], "rejected")
                self.assertIsNone(turns[0]["bound"])
                self.assertNotIn("receipt", turns[0])
                self.assertEqual(turns[1]["bound"], "left.hand.press_ms(lever,1000,400)")
                self.assertEqual(turns[2]["bound"], "left.hand.press_ms(lever,400,400)")
                self.assertEqual(result["final_scene"]["tick"], 1000)
                events = [json.loads(s) for s in (Path(tmp)/"run/events.jsonl").read_text().splitlines()]
                self.assertEqual([e["args"]["source"] for e in events if e["event"] == "rcl_run"],
                                 [turns[1]["bound"], turns[2]["bound"], "wait_remaining()"])
        asyncio.run(test())

    def test_sensor_history_during_two_lever_batches(self):
        from mcp import Client

        from examples.contact import operate, parameters
        from integrations.rua.switch import echo
        seed, variant = 43264, 3
        observed = []
        def fixed(role, user, png):
            if user == "wait_remaining()":
                return dict(raw=user)
            fields = json.loads(user)
            observed.append(fields)
            self.assertNotIn("branch", fields)
            self.assertNotIn("seed", fields)
            return dict(raw=fields["available_calls"][1])

        async def test():
            with tempfile.TemporaryDirectory() as tmp:
                with self.assertRaises(ValueError):
                    parameters("cue", "h1hand", seed, tmp, variant=3)
                server = parameters("echo", "h1hand", seed, tmp, variant=variant)
                async with Client(server) as client:
                    out = await operate(client, fixed, "echo", echo.instruction(seed),
                                        execute=True, panel="copy_channels")
                self.assertEqual(out["final_scene"]["tick"], 1000)
                first, second = observed
                self.assertEqual(first["available_calls"], second["available_calls"])
                old = second["past_panels"][0]
                self.assertEqual(old["age_ms"], 6800)
                self.assertEqual([old[k] for k in echo.SIDES], first["lights_left_to_right"])
                self.assertEqual([second["current_panel"][k] for k in echo.SIDES],
                                 list(echo.lights(seed, variant, 340, "live")))
        asyncio.run(test())

    def test_two_panel_lever_over_mcp(self):
        from mcp import Client

        from examples.contact import operate, parameters
        from integrations.rua.rsi import fingerprint
        from integrations.rua.switch.guides import sample
        row = next(r for e in read(ARCHIVES/"panels-development.jsonl.gz") if e["name"] == "sensed_series"
                   for r in e["rows"] if r["seed"] == 40462 and r["branch"] == 1)
        turns = iter(row["turns"])

        def replay(role, user, png):
            t = next(turns, None)
            self.assertIsNotNone(t)
            self.assertEqual(t["role"], fingerprint(role))
            self.assertEqual(t["light_sample"], sample(png))
            self.assertEqual(t["user_sha256"], hashlib.sha256(user.encode()).hexdigest())
            return t["generation"]

        async def test():
            with tempfile.TemporaryDirectory() as tmp:
                with self.assertRaises(ValueError):
                    parameters("switch", "h1", row["seed"], tmp, variant=2)
                server = parameters("switch", row["robot"], row["seed"], tmp, variant=1)
                async with Client(server) as client:
                    out = await operate(client, replay, "switch", row["instruction"], execute=True, panel="header")
                self.assertIsNone(next(turns, None))
                self.assertTrue(row["outcome"]["strict"])
                self.assertEqual(out["final_scene"], row["end"]["scene"])
                self.assertEqual(out["final_scene"]["tick"], 1000)
                for actual, original in zip(out["turns"], row["turns"]):
                    self.assertEqual(actual["check"], original["check"])
                    r = original["receipt"]
                    self.assertEqual(dict(actual["receipt"], before=r["before"], after=r["after"]), r)
        asyncio.run(test())

    @unittest.skipUnless(HAS_FETCH, "Install the Fetch stack")
    def test_bound_and_abbreviated_program_previews_do_not_move(self):
        from mcp import Client

        from examples.contact import operate, parameters
        from integrations.rua.tabletop.tasks import instruction, layout

        def choose(role, user, png):
            data = json.loads(user)
            if "current_menu" in data:
                row = next(s for s in data["current_menu"] if "swap,a,b,base" in s)
                return dict(raw=row.split()[0])
            return dict(raw=next(s for s in data["available_calls"] if "(swap," in s))

        async def test():
            with tempfile.TemporaryDirectory() as tmp:
                text = instruction("swap", layout("shared", 41600))
                server = parameters("table-shared", "h1hand", 41600, tmp, menu=True,
                                    references=True, pickup_column=True)
                async with Client(server) as client:
                    for method in ("forms", "semantic", "short"):
                        output = await operate(client, choose, "table-shared", text, menu=True, transfer=method)
                        self.assertEqual(output["final_scene"]["tick"], 0)
                        item, = output["turns"]
                        self.assertEqual(item["check"]["status"], "valid")
                        self.assertEqual(item["bound"].count("tool.transfer("), 3)
                        self.assertEqual(item["plan"]["planned_ms"], 8400 if method == "forms" else 6840)
                        self.assertEqual(len(item["plan"]["legs"]), 7 if method == "forms" else 6)
        asyncio.run(test())

    @unittest.skipUnless(HAS_FETCH, "Install the Fetch stack")
    def test_named_pattern_and_bound_preview_on_shared_table(self):
        from mcp import Client

        from examples.contact import operate, parameters
        from integrations.rua.tabletop.tasks import instruction, layout

        def write(role, user, png):
            self.assertIn("tool.apply(swap,x,y,temp)", role)
            self.assertIn("tool.apply(stack,x,y,r)", role)
            self.assertIn("tool.apply(transfer,x,y,r,s)", role)
            return dict(raw="tool.apply(swap,a,b,base)\nwait_remaining()")

        async def test():
            with tempfile.TemporaryDirectory() as tmp:
                text = instruction("swap", layout("shared", 41600))
                server = parameters("table-shared", "h1hand", 41600, tmp, menu=True,
                                    references=True, pickup_column=True)
                async with Client(server) as client:
                    args = client, write, "table-shared", text
                    preview = await operate(*args, menu=True, transfer="named")
                    self.assertEqual(preview["final_scene"]["tick"], 0)
                    self.assertEqual(preview["turns"][0]["plan"]["planned_ms"], 8400)
                    actual = await operate(*args, menu=True, transfer="named", execute=True)
                self.assertEqual(actual["final_scene"]["tick"], 210)
                result = actual["turns"][0]["result"]
                self.assertEqual(result["bound"], preview["turns"][0]["bound"])
                self.assertEqual(result["status"], "succeeded")
                self.assertEqual(len(result["legs"]), 7)
        asyncio.run(test())

    def check_record(self, task, seed, row, learned, calibrated, *, reviewed=False):
        from mcp import Client

        from examples.contact import operate, parameters
        turns = iter(row["turns"])

        def replay(role, user, png):
            from integrations.rua.rsi import fingerprint
            turn = next(turns, None)
            self.assertIsNotNone(turn, "Unexpected model call after the last recorded turn")
            self.assertEqual(fingerprint(role), row["system"])
            self.assertEqual(hashlib.sha256(user.encode()).hexdigest(), turn["user_sha256"])
            self.assertEqual(rgb_digest(png), turn["rgb"])
            return turn["generation"]

        async def test():
            with tempfile.TemporaryDirectory() as tmp:
                args = parameters(task, row.get("robot", "h1hand"), seed, tmp, calibrated, menu=reviewed)
                out = Path(tmp)/"log"
                async with Client(args) as client:
                    result = await operate(client, replay, task, row["instruction"], execute=True,
                                           learned=learned, out=out, menu=reviewed, reviewed=reviewed)
                self.assertEqual(len(list(out.glob("*.png"))), len(row["turns"])+1)
                self.assertEqual(len(result["turns"]), len(row["turns"]))
                self.assertEqual(result["final_scene"], row["end"]["scene"])
                for actual, old in zip(result["turns"], row["turns"]):
                    self.assertEqual(actual["check"], old["check"])
                    self.assertEqual("receipt" in actual, "receipt" in old)
                    if "receipt" in old:
                        ref = old["receipt"]
                        self.assertEqual(dict(actual["receipt"], before=ref["before"], after=ref["after"]), ref)
        asyncio.run(test())

    def test_nominal_push(self):
        row = next(e["record"] for e in read(ARCHIVES/"push-development.jsonl.gz")
                   if e["method"] == "nominal" and e["record"]["seed"] == 9004)
        self.assertEqual(row["turns"][0]["check"]["error"]["code"], "BATCH")
        self.assertTrue(row["outcome"]["passed"])
        self.check_record("push", 9004, row, False, False)

    @unittest.skipUnless(HAS_FETCH and (ARCHIVES/"fetch-development.jsonl.gz").exists(),
                         "Install the independent Fetch stack and development records")
    def test_fetch(self):
        row = next(e for e in read(ARCHIVES/"fetch-development.jsonl.gz")
                   if e["guide"] == "contact" and e["task"] == "pick")
        self.check_record("fetch-pick", row["seed"], row, False, False)

    @unittest.skipUnless(HAS_FETCH, "Install the Fetch stack")
    def test_reviewed_fetch_over_mcp(self):
        from integrations.rua.rsi import read_json
        policy = read_json(ARCHIVES/"refined-policy.json")
        checked = set()
        for entry in read(ARCHIVES/"refined.jsonl.gz"):
            task = entry["block"]
            if task not in checked and entry["method"] == policy[task]["chosen"]:
                row = entry["row"]
                self.check_record("fetch-"+task, row["seed"], row, False, False, reviewed=True)
                checked.add(task)
        self.assertEqual(checked, {"pick", "push", "slide"})

    @unittest.skipUnless(HAS_FETCH, "Install the Fetch stack")
    def test_menu_uses_only_the_advertised_pick_and_delivery_options(self):
        import json

        from mcp import Client

        from examples.contact import operate, parameters
        from integrations.rua.tabletop.tasks import instruction, layout, route

        async def test(task, seed, text, script):
            with tempfile.TemporaryDirectory() as tmp:
                args = parameters(task, "h1hand", seed, tmp, menu=True)
                def choose(role, user, png):
                    data = json.loads(user)
                    self.assertNotIn("palette", data)
                    self.assertNotIn("seed", data)
                    self.assertIn("menu", data)
                    options = [call for opt in data["menu"] for call in opt["calls"]]
                    src = next(script, f'wait_ms({data["remaining_ms"]})')
                    self.assertIn(src, options)
                    return dict(raw=src)
                async with Client(args) as client:
                    result = await operate(client, choose, task, text, execute=True, menu=True)
                self.assertEqual(result["final_scene"]["remaining_ms"], 0)
                self.assertTrue(all(t["receipt"]["status"] == "succeeded" for t in result["turns"]))
        seed = 12000
        spec = layout("swap", seed)
        calls = [cmd for a, b in route("swap", spec) for cmd in (f"tool.pick({a})", f"tool.place({b})")]
        asyncio.run(test("table-swap", seed, instruction("swap", spec), iter(calls)))
        asyncio.run(test("fetch-pick", 9701, "Grasp and hold", iter(["tool.pick(block)", "tool.reach(goal)"])))

    @unittest.skipUnless((ARCHIVES/"maze-development.jsonl.gz").exists(), "No Maze development records")
    def test_maze(self):
        row = next(e for e in read(ARCHIVES/"maze-development.jsonl.gz") if e["method"] == "travel")
        self.check_record("maze", row["seed"], row, False, False)

    def test_preview_then_three_route_legs(self):
        from mcp import Client

        from examples.contact import operate, parameters
        from integrations.rua.navigation.trials import registration
        seed = 11107
        refs, _, instruction = registration(seed)
        route = "body.route("+",".join(refs)+")"

        async def test():
            with tempfile.TemporaryDirectory() as tmp:
                server = parameters("maze", "h1hand", seed, tmp)
                async with Client(server) as client:
                    def operator(role, user, png):
                        self.assertIn("body.route", role)
                        return dict(raw=route if "wait_ms(2000)" not in user else "wait_ms(2000)")
                    a = await operate(client, operator, "maze", instruction, route=True)
                    self.assertEqual(a["final_scene"]["tick"], 0)
                    self.assertEqual(a["turns"][0]["check"]["planned_ms"], 18000)
                    self.assertEqual(len(a["turns"][0]["check"]["checks"]), 3)
                    b = await operate(client, operator, "maze", instruction, route=True, execute=True)
                    self.assertEqual(len(b["turns"]), 2)
                    result = b["turns"][0]["result"]
                    self.assertEqual(result["status"], "succeeded")
                    self.assertEqual([step["source"] for step in result["legs"]], [f"body.go({k})" for k in refs])
                    self.assertEqual(len({step["receipt"]["before"] for step in result["legs"]}), 3)
                    self.assertEqual(b["final_scene"]["tick"], 1000)
        asyncio.run(test())

    def test_save_cue_then_resolve_it_from_the_current_camera(self):
        import json

        from mcp import Client

        from examples.contact import operate, parameters
        from integrations.rua.navigation import cue, junction
        seed = 35400
        labels = junction.signs(seed)[0]

        def operator(role, user, png):
            data = json.loads(user)
            self.assertNotIn("seed", data)
            self.assertNotIn("variant", data)
            ms = data["remaining_ms"]
            if ms == 2000:
                return dict(raw="wait_ms(2000)")
            if not data["earlier_measurements"]:
                return dict(raw=f"remember({labels[0]})")
            earlier, = data["earlier_measurements"]
            self.assertEqual(earlier["age_ms"], 20000-ms)
            if ms > 8000:
                return dict(raw=f"body.go({labels[int(ms == 14000)]})")
            tags = earlier["points"][0]["tags"]
            dest, = [p["id"] for p in data["current_lamps"] if p["tags"] == tags]
            return dict(raw=f"body.go({dest})")

        async def test():
            with tempfile.TemporaryDirectory() as tmp:
                async with Client(parameters("cue", "h1hand", seed, tmp, variant=0)) as client:
                    args = client, operator, "cue", cue.request(seed)
                    preview = await operate(*args, memory="remember")
                    self.assertEqual(preview["turns"][0]["check"]["status"], "previewed")
                    self.assertEqual(preview["final_scene"]["tick"], 0)
                    actual = await operate(*args, memory="remember", execute=True)
                    self.assertEqual(actual["final_scene"]["tick"], 1000)
                    self.assertEqual(actual["turns"][0]["result"]["status"], "remembered")
                    self.assertEqual(actual["turns"][3]["generation"]["raw"],
                                     f"body.go({labels[junction.exit_index(seed, 0)]})")
        asyncio.run(test())

    def test_junction_preview_then_tag_change(self):
        from mcp import Client

        from examples.contact import operate, parameters
        from integrations.rua.navigation import junction
        seed, variant = 30000, 1
        labels, palette = junction.signs(seed)
        order = [0, 1, junction.exit_index(seed, 0)]
        tags = ["@"+palette[labels[i]] for i in order]
        src = "body.visit("+",".join(tags)+")"

        def operator(role, user, png):
            self.assertNotIn("variant", user)
            self.assertNotIn("seed", user)
            if "visit_arguments" in user:
                self.assertNotIn("observed_signs", user)
                self.assertNotIn('"ids"', user)
                for tag in tags:
                    self.assertIn(tag, user)
            return dict(raw=src if "body.visit" in role else "wait_ms(2000)")

        async def test():
            with tempfile.TemporaryDirectory() as tmp:
                server = parameters("junction", "h1hand", seed, tmp, variant=variant, heading=True)
                async with Client(server) as client:
                    args = client, operator, "junction", junction.request(seed)
                    a = await operate(*args)
                    self.assertEqual(a["final_scene"]["tick"], 0)
                    preview = a["turns"][0]["check"]
                    self.assertEqual(preview["first_check"]["status"], "valid")
                    self.assertEqual(preview["initial_calls"], [f"body.go({labels[i]})" for i in order])
                    b = await operate(*args, execute=True, sign_guide="scoped")
                    self.assertEqual(b["final_scene"]["tick"], 1000)
                    legs = b["turns"][0]["result"]["legs"]
                    self.assertEqual([r["selector"] for r in legs], tags)
                    finish = labels[junction.exit_index(seed, variant)]
                    self.assertEqual(legs[-1]["source"], f"body.go({finish})")
                    self.assertNotEqual(legs[-1]["source"], preview["initial_calls"][-1])
        asyncio.run(test())

    @unittest.skipUnless(HAS_FETCH, "Install the Fetch stack")
    def test_preview_then_three_transfers(self):
        from mcp import Client

        from examples.contact import operate, parameters
        from integrations.rua.tabletop.tasks import instruction, layout
        text = instruction("swap", layout("swap", 12864))
        raw = "tool.transfer(a,spare,b,home_a,a,home_b)"

        def agent(role, user, png):
            self.assertNotIn("palette", user)
            self.assertNotIn("seed", user)
            return dict(raw=raw if "tool.transfer" in role else "wait_ms(1560)")

        async def test():
            with tempfile.TemporaryDirectory() as tmp:
                server = parameters("table-swap", "h1hand", 12864, tmp, menu=True)
                async with Client(server) as client:
                    args = client, agent, "table-swap", text
                    a = await operate(*args, menu=True, transfer="plan")
                    self.assertEqual(a["final_scene"]["tick"], 0)
                    self.assertEqual(a["turns"][0]["check"]["planned_ms"], 1240)
                    self.assertEqual(a["turns"][0]["plan"]["planned_ms"], 6840)
                    def write_script(role, user, png):
                        return dict(raw="tool.transfer(a,spare)\ntool.transfer(b,home_a)\n"
                                        "tool.transfer(a,home_b)\nwait_remaining()")
                    check = await operate(client, write_script, "table-swap", text, menu=True, transfer="moves")
                    self.assertEqual(check["final_scene"]["tick"], 0)
                    self.assertEqual(check["turns"][0]["plan"]["planned_ms"], 8400)
                    self.assertEqual(check["turns"][0]["plan"]["legs"][-1], "wait_ms(1560)")
                    def write_order(role, user, png):
                        self.assertIn("tool.routine(xyx,x,y,temp,start_x,start_y)", role)
                        return dict(raw="tool.routine(xyx,a,b,spare,home_a,home_b)\nwait_remaining()")
                    learned = await operate(client, write_order, "table-swap", text, menu=True, transfer="routine")
                    self.assertEqual(learned["final_scene"]["tick"], 0)
                    self.assertEqual(learned["turns"][0]["bound"], write_script(None, None, None)["raw"])
                    self.assertEqual(learned["turns"][0]["plan"], check["turns"][0]["plan"])
                    b = await operate(*args, menu=True, transfer="plan", execute=True)
                    self.assertEqual(len(b["turns"]), 2)
                    result = b["turns"][0]["result"]
                    self.assertEqual(result["status"], "succeeded")
                    self.assertEqual(len({l["receipt"]["before"] for l in result["legs"]}), 6)
                    self.assertEqual(b["final_scene"]["tick"], 210)
        asyncio.run(test())

    @unittest.skipUnless(HAS_FETCH, "Install the Fetch stack")
    def test_tagged_stack_over_mcp(self):
        from mcp import Client

        from examples.contact import operate, parameters
        from integrations.rua.tabletop.tasks import instruction, layout

        def agent(role, user, png):
            self.assertIn('"observed_tags"', user)
            self.assertIn("on(a)", user)
            return dict(raw="tool.transfer(@red,base,@blue,on(@red))\nwait_remaining()")

        async def test():
            with tempfile.TemporaryDirectory() as tmp:
                text = instruction("stack", layout("stack", 12832))
                server = parameters("table-stack", "h1hand", 12832, tmp, menu=True, references=True)
                async with Client(server) as client:
                    args = client, agent, "table-stack", text
                    a = await operate(*args, menu=True, transfer="aliases")
                    self.assertIn("tool.transfer(a,base,b,top_a)", a["turns"][0]["bound"])
                    self.assertEqual(a["final_scene"]["tick"], 0)
                    b = await operate(*args, menu=True, transfer="aliases", execute=True)
                    self.assertEqual(b["final_scene"]["tick"], 210)
                    self.assertEqual(len(b["turns"]), 1)
                    self.assertEqual(b["turns"][0]["result"]["status"], "succeeded")
        asyncio.run(test())

    @unittest.skipUnless(HAS_FETCH, "Install the Fetch stack")
    def test_projected_obstruction_is_reported_to_next_turn_without_a_dispatch(self):
        import json

        from mcp import Client

        from examples.contact import operate, parameters
        from integrations.rua.tabletop.tasks import instruction, layout

        def agent(role, user, png):
            data = json.loads(user)
            self.assertEqual(data["blocked_by"], {"a": [], "b": []})
            if not data["attempts"]:
                return dict(raw="tool.transfer(b,top_a,a,top_b)\nwait_remaining()")
            attempt, = data["attempts"]
            self.assertEqual(attempt["blocked_by"], ["b"])
            self.assertEqual(attempt["target"], "a")
            self.assertEqual(attempt["attempts"], [])
            return dict(raw="tool.transfer(a,base,b,top_a)\nwait_remaining()")

        async def test():
            with tempfile.TemporaryDirectory() as tmp:
                text = instruction("stack", layout("stack", 12832))
                server = parameters("table-stack", "h1hand", 12832, tmp, menu=True, pickup_column=True)
                async with Client(server) as client:
                    result = await operate(client, agent, "table-stack", text, menu=True, transfer="access",
                                           execute=True)
                    self.assertEqual(result["final_scene"]["tick"], 210)
                    a, b = result["turns"]
                    self.assertEqual(a["result"]["error"]["code"], "PROJECTED_BLOCKED")
                    self.assertEqual(b["result"]["status"], "succeeded")
        asyncio.run(test())

    @unittest.skipUnless(HAS_FETCH, "Install the Fetch stack")
    def test_numbered_table_rows_are_scoped_to_the_latest_observation(self):
        import json

        from mcp import Client

        from examples.contact import operate, parameters
        from integrations.rua.tabletop.tasks import instruction, layout
        calls = ["tool.transfer(a,spare)", "tool.transfer(b,home_a)", "tool.transfer(a,home_b)", "wait_remaining()"]

        def agent(role, user, png):
            data = json.loads(user)
            self.assertNotIn("palette", data)
            self.assertNotIn("seed", data)
            self.assertNotIn("score", data)
            want = calls[len(data["previous"])]
            option, = [r for r in data["current_menu"] if r["source"] == want]
            return dict(raw=f'select({option["id"]})')

        async def test():
            with tempfile.TemporaryDirectory() as tmp:
                seed = 12870
                server = parameters("table-swap", "h1hand", seed, tmp, menu=True, references=True, pickup_column=True)
                async with Client(server) as client:
                    args = client, agent, "table-swap", instruction("swap", layout("swap", seed))
                    preview = await operate(*args, menu=True, transfer="indexed")
                    self.assertEqual(preview["final_scene"]["tick"], 0)
                    self.assertEqual(preview["turns"][0]["bound"], calls[0])
                    result = await operate(*args, menu=True, transfer="reverse", execute=True)
                    self.assertEqual(result["final_scene"]["tick"], 210)
                    self.assertEqual([r["result"]["bound"] for r in result["turns"]], calls)
                    self.assertTrue(all(t["result"]["status"] == "succeeded" for t in result["turns"]))
        asyncio.run(test())

    @unittest.skipUnless(HAS_FETCH, "Install the Fetch stack")
    def test_inspect_then_revise_over_mcp(self):
        import json

        from mcp import Client

        from examples.contact import operate, parameters
        from integrations.rua.tabletop.tasks import instruction, layout
        text = instruction("swap", layout("swap", 12864))
        candidate = "tool.transfer(a,spare,b,home_b)\nwait_remaining()"
        revision = "tool.transfer(a,spare,b,home_a,a,home_b)\nwait_remaining()"

        def agent(role, user, png):
            data = json.loads(user)
            if "unexecuted_draft" not in data:
                return dict(raw=candidate)
            self.assertTrue(data["draft_projection"]["moves"][1]["already_there"])
            self.assertEqual(data["unexecuted_draft"], candidate)
            self.assertEqual(data["remaining_ms"], 8400)
            return dict(raw=revision)

        async def test():
            with tempfile.TemporaryDirectory() as tmp:
                server = parameters("table-swap", "h1hand", 12864, tmp, menu=True, references=True)
                async with Client(server) as client:
                    args = client, agent, "table-swap", text
                    a = await operate(*args, menu=True, transfer="project")
                    self.assertEqual(a["turns"][0]["check"]["status"], "previewed")
                    self.assertEqual(a["final_scene"]["tick"], 0)
                    b = await operate(*args, menu=True, transfer="project", execute=True)
                    first, second = b["turns"]
                    self.assertFalse(first["result"]["legs"])
                    self.assertEqual(second["generation"]["raw"], revision)
                    self.assertEqual(second["result"]["status"], "succeeded")
                    self.assertEqual(b["final_scene"]["tick"], 210)
        asyncio.run(test())

    def test_route_and_hold_is_four_dispatches(self):
        from mcp import Client

        from examples.contact import operate, parameters
        from integrations.rua.navigation.trials import registration
        seed = 11107
        refs, _, instruction = registration(seed)

        def operator(role, user, png):
            self.assertIn("body.route_hold", role)
            self.assertIn("body.route_hold", user)
            return dict(raw="body.route_hold("+",".join(refs)+")")

        async def test():
            with tempfile.TemporaryDirectory() as tmp:
                server = parameters("maze", "h1hand", seed, tmp)
                async with Client(server) as client:
                    a = await operate(client, operator, "maze", instruction, route_hold=True)
                    self.assertEqual(a["final_scene"]["tick"], 0)
                    self.assertEqual(a["turns"][0]["check"]["planned_ms"], 20000)
                    self.assertEqual(len(a["turns"][0]["check"]["checks"]), 4)
                    b = await operate(client, operator, "maze", instruction, route_hold=True, execute=True)
                    self.assertEqual(len(b["turns"]), 1)
                    result = b["turns"][0]["result"]
                    self.assertEqual(result["status"], "succeeded")
                    self.assertEqual(result["legs"][-1]["source"], "wait_ms(2000)")
                    self.assertEqual(len({step["receipt"]["before"] for step in result["legs"]}), 4)
                    self.assertEqual(b["final_scene"]["tick"], 1000)
        asyncio.run(test())
