"""Single-writer session shared by the mock and physical simulation adapters."""

import re
from copy import deepcopy
from uuid import uuid4

from .checker import check_group, validate
from .compact import COMPACT, catalog, expand
from .language import RCLError, compile_rcl
from .preview import schedule


class Session:
    def _bind(self, tree):
        self._tree = tree
        self._nodes = {n["path"]: n for n in tree["nodes"]}
        self._history = {}

    def observe(self):
        return deepcopy(self._tree)

    def _preflight(self, program, planned_ms):
        """Check backend-specific timing and feasibility, without stepping."""

    def _execute_step(self, step, group, result):
        raise NotImplementedError

    def _annotate(self, result):
        """Optionally add an episode outcome independent of motion status."""

    def catalog(self):
        return catalog(self.observe())

    def _prepare(self, snapshot, source, syntax):
        if snapshot != self._tree["snapshot"]:
            raise RCLError("STALE", "Observe again before submitting a new batch")
        if syntax == COMPACT:
            source = expand(source, self._tree)
        elif syntax != "rcl":
            raise RCLError("SYNTAX_VERSION", "Choose rcl or "+COMPACT)
        program = compile_rcl(source)
        ms = validate(program, self._tree)
        self._preflight(program, ms)
        return program, ms, source

    def check(self, snapshot, source, *, syntax="rcl", preview=False):
        try:
            if type(preview) is not bool:
                raise RCLError("INPUT", "preview must be a boolean")
            program, ms, expanded = self._prepare(snapshot, source, syntax)
            reply = dict(status="valid", planned_ms=ms)
            if syntax == COMPACT:
                reply["canonical"] = expanded
            if preview:
                reply["preview"] = schedule(program)
            return reply
        except RCLError as exc:
            return dict(status="rejected", error=exc.detail)

    def run(self, request_id, snapshot, source, *, syntax="rcl"):
        result = dict(
            request_id=request_id, before=snapshot, after=self._tree["snapshot"],
            status="rejected", elapsed_ms=0, reports=[],
        )
        if not isinstance(request_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", request_id):
            result["error"] = dict(code="BAD_ID", message="Invalid request ID")
            return result
        if request_id in self._history:
            original, previous = self._history[request_id]
            if original == (snapshot, syntax, source):
                return deepcopy(previous)
            result["error"] = dict(code="ID_CONFLICT", message="ID already used")
            return result
        try:
            program, _, _ = self._prepare(snapshot, source, syntax)
            self._tree["snapshot"] = result["after"] = uuid4().hex
            result["status"] = "failed"
            for i, group in enumerate(program["steps"]):
                check_group(group.get("do", []), self._nodes, i, self._tree.get("scene"))
                self._execute_step(i, group, result)
                if any(r["status"] == "failed" for r in result["reports"]):
                    raise RCLError("OUT_OF_TOLERANCE", "Observe before replanning", step=i)
            result["status"] = "succeeded"
        except RCLError as exc:
            result["error"] = exc.detail
        result["after"] = self._tree["snapshot"]
        self._annotate(result)
        self._history[request_id] = (snapshot, syntax, source), deepcopy(result)
        return result
