"""Forward this study's usual inference pipe to one inherited socket. Run via integrations.rua.interleave."""

import runpy
import socket
import sys
from pathlib import Path
from types import SimpleNamespace


def main():
    # Keep the study's own imports, argument parsing, prompts, simulator and packing code.
    sys.path[0] = str(Path.cwd())
    from integrations.rua.contact import inference

    fd, module, *args = sys.argv[1:]
    sys.argv = [module, *args]
    with socket.socket(fileno=int(fd)) as channel:
        class Attached(inference.Inference):
            def __enter__(self):
                self.proc = SimpleNamespace(stdin=channel.makefile("w", encoding="utf-8"),
                                            stdout=channel.makefile("r", encoding="utf-8"))
                return self

            def __exit__(self, *exc):
                self.proc.stdin.close()
                self.proc.stdout.close()

        inference.Inference = Attached
        runpy.run_module(module, run_name="__main__")


if __name__ == "__main__":
    main()
