"""Single-writer session shared by the mock and physical simulation adapters."""

import re
from copy import deepcopy
from threading import Event, Lock
from uuid import uuid4

from .checker import check_group, validate
from .compact import COMPACT, catalog, expand
from .language import RCLError, compile_rcl
from .preview import first_difference, schedule


class Session:
    def _bind(self, tree):
        self._tree = tree
        self._nodes = {n["path"]: n for n in tree["nodes"]}
        self._history = {}
        self._reference_logs = None
        # Resetting a simulator scene must not restore the old operator's authority.
        if not hasattr(self, "_revoked"):
            self._revoked = Event()
            self._instruction_lock = Lock()
            self._instruction_revision = self._seen_revision = None

    @property
    def revoked(self):
        return self._revoked.is_set()

    def revoke(self):
        """Owner-only, one-way withdrawal of new dispatches. An admitted group may still finish."""
        self._revoked.set()

    def _require_control(self):
        if self.revoked:
            raise RCLError("CONTROL_REVOKED", "No further actions in this session")

    def revise(self, revision):
        """Owner only. Supersede old plans without waiting for the single writer."""
        if type(revision) is not int or not 1 <= revision <= 2**53 - 1:
            raise RCLError("INPUT", "Use a positive safe integer for the instruction revision")
        with self._instruction_lock:
            if self._instruction_revision is not None and revision <= self._instruction_revision:
                return False
            self._instruction_revision = revision
            return True

    def _sync_instruction(self):
        # Only the session writer touches the tree. The owner may signal a
        # change during a long preflight or while a group is in progress.
        with self._instruction_lock:
            if self._instruction_revision != self._seen_revision:
                self._tree["snapshot"] = uuid4().hex
                self._seen_revision = self._instruction_revision

    def observe(self):
        self._sync_instruction()
        view = deepcopy(self._tree)
        if self._seen_revision is not None:
            view["instruction_revision"] = self._seen_revision
        return view

    def _admit_group(self, step, result):
        with self._instruction_lock:
            if self.revoked:
                result["status"] = "interrupted"
                raise RCLError("CONTROL_REVOKED", "No further action groups in this session", step=step)
            if self._instruction_revision != self._batch_revision:
                result["status"] = "interrupted" if step else "rejected"
                raise RCLError("STALE", "The instruction changed. Observe before replanning", step=step)

    def _instruction_changed(self):
        with self._instruction_lock:
            return self._instruction_revision != self._batch_revision

    def _stream_moves(self, actions):
        """All members share the clock, the same end time and the same cut."""
        return bool(actions) and all(
            a["op"] == "move" and a["ms"] == actions[0]["ms"]
            and "revision_tick_ms" in self._nodes[a["target"]]["actions"]["move"]
            for a in actions
        )

    def _preflight(self, program, planned_ms):
        """Check backend-specific timing and feasibility, without stepping."""

    def _execute_step(self, step, group, result):
        raise NotImplementedError

    def _annotate(self, result):
        """Optionally add an episode outcome independent of motion status."""

    def catalog(self):
        return catalog(self.observe())

    def durations(self, *, window_ms=None):
        """Return compact timing templates for a single observation without stepping."""
        from .usage import durations
        return durations(self.observe(), window_ms=window_ms)

    def _prepare(self, snapshot, source, syntax):
        self._require_control()
        self._sync_instruction()
        if snapshot != self._tree["snapshot"]:
            raise RCLError("STALE", "Observe again before submitting a new batch")
        if syntax == COMPACT:
            source = expand(source, self._tree)
        elif syntax != "rcl":
            raise RCLError("SYNTAX_VERSION", "Choose rcl or "+COMPACT)
        program = compile_rcl(source)
        ms = validate(program, self._tree)
        self._preflight(program, ms)
        self._require_control()
        self._sync_instruction()
        if snapshot != self._tree["snapshot"]:
            raise RCLError("STALE", "The observation changed during preflight")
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
            rejected = dict(status="rejected", error=exc.detail)
            if preview is True and exc.diagnostic is not None:
                rejected["diagnostic"] = exc.diagnostic
            return rejected

    def compare(self, snapshot, source, reference, *, syntax="rcl", reference_syntax=None):
        """Preflight two programs against one snapshot without authorizing motion."""
        side = "source"
        try:
            program, ms, _ = self._prepare(snapshot, source, syntax)
            side = "reference"
            other, _, _ = self._prepare(snapshot, reference, syntax if reference_syntax is None else reference_syntax)
        except RCLError as exc:
            return dict(status="rejected", side=side, error=exc.detail)
        diff = first_difference(program, other)
        if diff is not None:
            return dict(status="different", difference=diff)
        return dict(status="match", planned_ms=ms)

    def enable_reference_log(self):
        """Owner opt-in for future requests. Use the samples already taken by the driver."""
        if "scene" not in self._tree:
            raise RCLError("UNSUPPORTED", "Group reference evidence needs a scene clock")
        if self._reference_logs is None:
            self._reference_logs = {}

    def reference_log(self, request_id):
        """Return a separate record for the original request, including on exact-ID retry."""
        if (self._reference_logs is None or not isinstance(request_id, str)
                or request_id not in self._reference_logs):
            raise RCLError("NO_RECORD", "No recorded references for this request")
        return deepcopy(self._reference_logs[request_id])

    def _record_step(self, step, group, result, samples):
        names = {a["ref"] for a in group.get("do", []) if a["op"] in ("go", "reach") and "ref" in a}
        if not names:
            return self._execute_step(step, group, result)
        # _execute_step may refresh a scene in place. Copy only the points
        # used by this group, before entering the controller.
        scene = self._tree["scene"]
        positions = {ref: list(scene["objects"][ref]["position_m"]) for ref in sorted(names)}
        tick, elapsed = scene["tick"], result["elapsed_ms"]
        try:
            return self._execute_step(step, group, result)
        finally:
            # A revision can still be observed by the driver's last admission
            # check. A group that never started consumed no references.
            if result["elapsed_ms"] > elapsed:
                samples.append(dict(step=step, tick=tick, positions_m=positions))

    def run(self, request_id, snapshot, source, *, syntax="rcl"):
        self._sync_instruction()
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
        log = None
        if self._reference_logs is not None:
            log = dict(request_id=request_id, before=snapshot, robot=self._tree["robot"],
                       profile=self._tree["profile"], tick_ms=self._tree["scene"]["tick_ms"], groups=[])
        try:
            program, _, _ = self._prepare(snapshot, source, syntax)
            self._batch_revision = self._seen_revision
            self._tree["snapshot"] = result["after"] = uuid4().hex
            result["status"] = "failed"
            for i, group in enumerate(program["steps"]):
                check_group(group.get("do", []), self._nodes, i, self._tree.get("scene"))
                # Never split a device command. Some controllers can check
                # for revised instructions between synchronized references.
                self._admit_group(i, result)
                if log is not None and i:
                    self._record_step(i, group, result, log["groups"])
                else:
                    self._execute_step(i, group, result)
                if any(r["status"] == "failed" for r in result["reports"]):
                    raise RCLError("OUT_OF_TOLERANCE", "Observe before replanning", step=i)
            result["status"] = "succeeded"
        except RCLError as exc:
            result["error"] = exc.detail
        self._sync_instruction()
        result["after"] = self._tree["snapshot"]
        self._annotate(result)
        self._history[request_id] = (snapshot, syntax, source), deepcopy(result)
        if log is not None:
            self._reference_logs[request_id] = dict(log, after=result["after"])
        return result
