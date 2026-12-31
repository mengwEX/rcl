"""Alternative views of the same interrupted group using named RCL points."""

import json

from .origin_view import Origins

VIEWS = ("references", "examples", "directional", "combined")


class Anchored(Origins):
    """Offer body directions and examples independently of the requested goal."""

    def __init__(self, view):
        if view not in VIEWS:
            raise ValueError(view)
        super().__init__("references")
        self.directional = view in ("directional", "combined")
        self.illustrated = view in ("examples", "combined")

    def observation_tree(self):
        tree = super().observation_tree()
        if self.directional:
            for node in tree["nodes"]:
                if node["path"] in {s + ".tool" for s in self.origins}:
                    node["actions"]["reach"]["move_from_mm"] = True
        return tree

    def messages(self, tree):
        chat = super().messages(tree)
        if not self.origins:
            return chat
        if self.directional:
            chat[0]["content"][0]["text"] += (
                " move_from_mm(id,direction,distance) reaches a body-direction offset from a named point"
                " in one motion. move_mm(direction,distance) always starts at the current reading."
            )
        if self.illustrated:
            # Same worked contrast for every instruction. The fixed example is
            # forward in the X5 body frame, equivalent to world +Y.
            packet = chat[-1]["content"][-1]
            text = json.loads(packet["text"])
            samples = {}
            for side in self.origins:
                tool, point = f"{side}.tool.", f"{side}_start"
                samples[side] = {
                    "back to the start / 回到起点": tool + f"reach({point})",
                    "12 mm forward of the start / 起点前方 12 毫米": tool
                    + (
                        f"move_from_mm({point},forward,12)"
                        if self.directional
                        else f"offset_mm({point},0,12,0)"
                    ),
                    "12 mm forward from here / 从当前位置向前 12 毫米": tool
                    + "move_mm(forward,12)",
                }
            text[
                "examples_only_choose_origin_then_use_requested_direction_and_distance"
            ] = samples
            packet["text"] = json.dumps(text, ensure_ascii=False, separators=(",", ":"))
        return chat
