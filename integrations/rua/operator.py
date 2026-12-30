"""RUA receives only RGB, the user's instruction, public tree data and local receipts."""

import json
import time
from dataclasses import dataclass
from pathlib import Path

from rcl.compact import catalog

MODEL = "Qwen/Qwen3-VL-4B-Instruct"
REVISION = "ebb281ec70b05090aa6165b016eac8ec08e71b17"
BUDGET = 144

ROLE = """You are the operator of a simulated robot. Output exactly one executable RCL program.
Use only advertised actions and the current observation. No prose, labels, Python or Markdown.
The camera labels identify registered inspection points. Match colors visually.
XYZ coordinates are world millimetres. A target is the desired tool origin, not a contact point.
Do not repeat a rejected or ineffective program. Reinspect locations after motion.
A successful action means the commanded motion was achieved. Check the user's actual objective."""

GRAMMAR = """Write rcl("dual_arm/0.3") followed by one or more .calls. No spaces inside quantities.
Use left.tool or right.tool for motion and left.gripper or right.gripper for closure.
Valid calls (substitute actual names and numbers):
TOOL.reach(id,800ms) or TOOL.reach(Xmm,Ymm,Zmm,world,800ms)
TOOL.move(direction,Nmm,body,800ms) with forward=+X,back=-X,left=+Y,right=-Y,up=+Z,down=-Z
GRIPPER.curl(N%,800ms) absolute closure, 0% open to 100% closed.
Chain with dots. Use .parallel(call,call) for two to four different resources, without inner leading dots.
Use 800ms per action unless the observation requires otherwise."""


def mm(values):
    return [round(x*1000, 2) for x in values]


def snapshot(tree, grammar=GRAMMAR):
    """Compact, deterministic view of the advertised interface without snapshot secrets."""
    scene = tree["scene"]
    parts = {}
    for node in tree["nodes"]:
        actions = {k: c for k, c in node["actions"].items() if c["enabled"]}
        if not actions:
            continue
        key = node["path"]
        item = {"actions": list(actions)}
        if key in scene["sites"]:
            item["xyz_mm"] = mm(scene["sites"][key]["position_m"])
        if "reach" in actions:
            reach = actions["reach"]
            item["box_mm"] = [mm(reach[k]) for k in ("low_m", "high_m")]
        if "move" in actions:
            item["max_move_mm"] = actions["move"]["max_m"] * 1000
        if "curl" in actions:
            item["closure_percent"] = round(node["state"]["fraction"]*100, 1)
        item["ms"] = [max(c["min_ms"] for c in actions.values()), min(c["max_ms"] for c in actions.values())]
        parts[key] = item
    if grammar in (SHORT, OFFSET):
        calls = catalog(tree)["calls"]
        for path, item in parts.items():
            item["actions"] = [key.rsplit(".", 1)[-1] for key in calls if key.rsplit(".", 1)[0] == path
                               and (grammar == OFFSET or not key.endswith(".offset_mm"))]
    return dict(profile=tree["profile"], tick_ms=scene["tick_ms"], parts=parts,
                points_mm={key: mm(obj["position_m"]) for key, obj in sorted(scene["objects"].items())})


def receipt(reply):
    out = {"status": reply["status"]}
    if "error" in reply:
        out["error"] = reply["error"]
    for r in reply.get("reports", []):
        err = r["error"]
        if isinstance(err, (int, float)):
            key, scale = {"m": ("mm", 1000), "ms": ("ms", 1), "rad": ("rad", 1),
                          "fraction": ("percentage_points", 100)}[r["unit"]]
            out.setdefault("errors", []).append([r["action"]["target"], key, round(err*scale, 2)])
    return out


def messages(instruction, image, tree, memory, grammar=GRAMMAR):
    state = json.dumps(snapshot(tree, grammar), ensure_ascii=True, separators=(",", ":"))
    prompt = f"Instruction: {instruction}\n"
    if memory:
        prompt += "Previous attempts (oldest first): " + json.dumps(memory, separators=(",", ":"))+"\n"
    prompt += "Current observation: "+state+"\nOutput the program."
    return [{"role": "system", "content": [{"type": "text", "text": ROLE+"\n"+grammar}]},
            {"role": "user", "content": [{"type": "image", "image": image},
                                          {"type": "text", "text": prompt}]}]


@dataclass
class Generation:
    raw: str
    input_tokens: int
    output_tokens: int
    seconds: float


class Operator:
    """Frozen local vision-language model. This class never imports a task or a driver."""

    def __init__(self, path=None, device="cuda"):
        import torch
        from transformers import AutoProcessor, Qwen3VLForConditionalGeneration
        self.torch = torch
        self.device = device
        opts = {"local_files_only": True} if path else {"revision": REVISION}
        source = str(Path(path).resolve()) if path else MODEL
        self.processor = AutoProcessor.from_pretrained(source, **opts)
        self.model = Qwen3VLForConditionalGeneration.from_pretrained(
            source, dtype=torch.bfloat16, device_map={"": device}, attn_implementation="sdpa", **opts).eval()
        self.model.generation_config.do_sample = False
        for key in ("top_k", "top_p", "temperature"):
            setattr(self.model.generation_config, key, None)

    def generate(self, chat):
        t0 = time.perf_counter()
        inputs = self.processor.apply_chat_template(chat, tokenize=True, add_generation_prompt=True,
                                                     return_dict=True, return_tensors="pt").to(self.device)
        with self.torch.inference_mode():
            generated = self.model.generate(**inputs, max_new_tokens=BUDGET, do_sample=False, use_cache=True)
        n = inputs.input_ids.size(-1)
        out = generated[0, n:].tolist()
        text = self.processor.decode(out, skip_special_tokens=True, clean_up_tokenization_spaces=False)
        return Generation(text, n, len(out), round(time.perf_counter()-t0, 4))

# The initial generic grammar card led to literal placeholder copying.
# Give the same compiler complete, type-correct examples before testing new syntax.
EXAMPLES = """Output starts with rcl("dual_arm/0.3"). Use the exact resource names in 'parts'.
Use the lowercase ID printed above the colored circle as the argument to reach. IDs are unquoted.
Numbers always need the units mm, % or ms. Use 800ms per action.
These are syntax examples with fictional points p and q. Substitute current IDs, parts and values.
rcl("dual_arm/0.3").left.tool.reach(p,800ms).left.gripper.curl(50%,800ms)
rcl("dual_arm/0.3").parallel(left.tool.reach(p,800ms),left.gripper.curl(30%,800ms),right.tool.reach(q,800ms),right.gripper.curl(70%,800ms))
A world point needs three signed coordinates. Compute any offset before writing the final XYZ.
rcl("dual_arm/0.3").right.tool.reach(300mm,-70mm,1050mm,world,800ms)
Relative moves chain after a reach. forward=+X, back=-X, left=+Y, right=-Y, up=+Z, down=-Z.
rcl("dual_arm/0.3").right.tool.move(up,10mm,body,800ms)"""

CARDS = {"explicit": GRAMMAR, "examples": EXAMPLES}

SHORT = """Write the first action directly, no header. Use the exact resource names in 'parts'.
Use the lowercase ID printed above the colored circle as the argument to reach. IDs are unquoted.
Write bare numbers. Units are in the operation names. All actions default to 800ms.
These are syntax examples with fictional points p and q. Substitute current IDs, parts and values.
left.tool.reach(p).left.gripper.curl_pct(50)
parallel(left.tool.reach(p),left.gripper.curl_pct(30),right.tool.reach(q),right.gripper.curl_pct(70))
A world point needs three signed coordinates. Compute any offset before writing the final XYZ.
right.tool.reach_mm(300,-70,1050)
Relative moves chain after a reach. forward=+X, back=-X, left=+Y, right=-Y, up=+Z, down=-Z.
right.tool.move_mm(up,10)"""

OFFSET = SHORT.replace("Compute any offset before writing the final XYZ.", "").replace(
    "Relative moves", "For a world XYZ offset from a marker, use offset_mm(id,dx,dy,dz) directly.\n"
    "left.tool.offset_mm(p,-10,20,15)\nRelative moves")
CARDS.update(short=SHORT, offset=OFFSET)
