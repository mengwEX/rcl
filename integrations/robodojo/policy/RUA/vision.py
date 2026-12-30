"""Local optional multimodal generation. No evaluator imports."""

import time
from dataclasses import dataclass
from pathlib import Path

MODEL = "Qwen/Qwen3-VL-4B-Instruct"
REVISION = "ebb281ec70b05090aa6165b016eac8ec08e71b17"
BUDGET = 144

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
