"""Optional observation of where an interrupted translation actually started."""

import json

from rcl.compact import catalog

from .policy.RUA.agent import Episode

VIEWS = ("current", "coordinates", "references")


class Origins(Episode):
    """Scope measured world points to the next instruction, on one robot."""

    def __init__(self, view):
        super().__init__()
        if view not in VIEWS:
            raise ValueError(view)
        self.view = view
        self.origins = {}
        self.begin = None

    def observe(self, state, detail, images):
        visible = "cam_head" in images
        if self.scope is not None and self.scope != (detail, visible):
            self.origins = {}
            if self.view != "current" and self.last and all(self.scope) and detail and visible and self.begin:
                # The group start is a sensor reading. Neither time in the
                # client queue nor the requested distance tells us progress.
                for action in self.last[1].get("do", []):
                    if action["op"] in ("move", "reach", "pose"):
                        side = action["target"].split(".")[0]
                        self.origins[side] = self.begin[side]
            self.begin = None
        super().observe(state, detail, images)

    def plan_next(self, operator):
        if not self.pending and self.state:
            self.begin = {side: tuple(v["position_m"]) for side, v in self.state.items()}
        super().plan_next(operator)

    def observation_tree(self):
        tree = super().observation_tree()
        if self.view == "references":
            for side, xyz in self.origins.items():
                tree["scene"]["objects"][side + "_start"] = {"role": "target", "position_m": list(xyz)}
        return tree

    def messages(self, tree):
        chat = super().messages(tree)
        if not self.origins:
            return chat
        packet = chat[-1]["content"][-1]
        text = json.loads(packet["text"])
        text["interrupted_group_start_world_mm"] = {
            side + "_start": [round(x * 1000, 3) for x in xyz] for side, xyz in self.origins.items()
        }
        if self.view == "references":
            available = catalog(tree)["calls"]
            for side in self.origins:
                for verb in ("reach", "offset_mm"):
                    call = available[f"{side}.tool.{verb}"]
                    text["calls_default_ms"][call["signature"]] = call["ms"]
            note = (
                " Named points are measured tool positions at the start of the interrupted group. "
                "Use reach(id) to reach a point or offset_mm(id,dx,dy,dz) for a world offset. "
                "Use a bare point name from interrupted_group_start_world_mm as id."
            )
        else:
            note = (
                " The extra coordinates are measured tool positions at the start of the interrupted group. "
                "Use reach_mm(x,y,z) for a position in world mm."
            )
        chat[0]["content"][0]["text"] += note
        packet["text"] = json.dumps(text, ensure_ascii=False, separators=(",", ":"))
        return chat
