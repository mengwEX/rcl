"""Run and verify synchronous client plans over ordinary RCL requests."""

from rcl.conformance import check_tree
from rcl.session import Session

from .report import require


def execute(generator, call):
    value = None
    while True:
        try:
            name, args = generator.send(value)
        except StopIteration as done:
            return done.value
        value = call(name, args)


class Replay:
    def __init__(self, tree, result, host, preflight=None):
        self.tree, self.result, self.host = tree, result, host
        self.index = -1
        self.preflight = preflight

    def __call__(self, name, args):
        if name == "check":
            self.index += 1
            require(self.index < len(self.result["legs"]) and
                    self.result["legs"][self.index]["source"] == args["source"], "Missing or altered plan step")
            local = Session()
            local._bind(self.tree)
            if self.preflight:
                local._preflight = lambda program, ms: self.preflight(self.tree, program)
            require(local.observe()["snapshot"] == args["snapshot"], "Stale plan command")
            check = local.check(**args)
            require(check == self.result["legs"][self.index]["check"], "Plan preflight mismatch")
            return check
        leg = self.result["legs"][self.index]
        if name == "observe":
            self.tree = leg["after"]
            check_tree(self.tree)
            if self.host:
                require(dict(self.host.observe(), snapshot=self.tree["snapshot"]) == self.tree,
                        "Plan re-observation drift")
            return self.tree
        require(name == "run" and args["source"] == leg["source"] and "receipt" in leg and "after" in leg,
                "Unknown dispatch")
        r = leg["receipt"]
        ack = leg["after"]
        now = self.tree["scene"]
        require(r["request_id"] == args["request_id"] and r["before"] == args["snapshot"] == self.tree["snapshot"]
                and r["after"] == ack["snapshot"] != r["before"] and
                r["status"] in ("succeeded", "failed", "interrupted") and
                0 < r["elapsed_ms"] <= leg["check"]["planned_ms"] and
                (ack["scene"]["tick"]-now["tick"])*now["tick_ms"] == r["elapsed_ms"], "Invalid dispatch record")
        if self.host:
            snap = self.host.observe()["snapshot"]
            v = self.host.run(**dict(args, snapshot=snap))
            require(v["before"] == snap and v["after"] == self.host.observe()["snapshot"] and
                    dict(v, before=r["before"], after=r["after"]) == r, "Motion or status drift")
        return r
