"""A synchronized, replaceable move on either of the two bench arm encoders."""

from contextlib import contextmanager

from examples.arm import BenchArm, NATIVE
from rcl.adapter import Adapter, Feedback
from rcl.compact import COMPACT


class StreamingArm(BenchArm):
    """In-memory arm. One advance applies one reference and reads the encoder."""

    def __init__(self, model="mm", on_tick=None):
        super().__init__(model)
        self.on_tick = on_tick

    def describe(self):
        tree = super().describe()
        tool = next(n for n in tree["nodes"] if n["path"] == "tool")
        tool["actions"]["move"]["revision_tick_ms"] = tree["scene"]["tick_ms"]
        return tree

    @contextmanager
    def move_stream(self, group):
        (move,) = group["do"]
        start = self.position()
        end = self._target(move, start)
        elapsed = 0

        def advance():
            nonlocal elapsed
            elapsed += 10
            self.tick += 1
            position = [a + (b - a) * elapsed / move["ms"] for a, b in zip(start, end)]
            self.raw_position = self._encode(position)
            measured = [b - a for a, b in zip(start, self.position())]
            if self.on_tick:
                self.on_tick(self)
            return Feedback(elapsed, (measured,))

        # No queue. On exit this fixture holds its last measured position.
        yield advance


if __name__ == "__main__":
    for name in NATIVE:
        arm = StreamingArm(name, lambda device: host.revise(2) if device.tick == 13 else None)
        host = Adapter(arm)
        host.revise(1)
        view = host.observe()
        source = "tool.move_mm(up,40,400ms).tool.gripper.curl_pct(50)"
        receipt = host.run("first", view["snapshot"], source, syntax=COMPACT)
        if (receipt["status"] != "interrupted" or receipt["elapsed_ms"] != 130
                or len(receipt["reports"]) != 1 or arm.closure() != 0):
            raise RuntimeError(receipt)
        print(name, receipt["status"], receipt["elapsed_ms"], receipt["reports"][0]["actual"])
