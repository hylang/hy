"""Coverage.py plugin for Hy source files."""

import collections
import dis
import os
import sys
import types
import uuid

from coverage import CoverageData
from coverage.plugin import CoveragePlugin, FileReporter, FileTracer

from hy import read_many
from hy.compiler import hy_compile
from hy.expansion import expansion_active


COMPILE_TIME_CONTEXT = "hy-compile-time"

_UNCONDITIONAL_JUMPS = frozenset(
    {
        "JUMP_ABSOLUTE",
        "JUMP_BACKWARD",
        "JUMP_BACKWARD_NO_INTERRUPT",
        "JUMP_FORWARD",
    }
)
_RETURN_OPS = frozenset({"RAISE_VARARGS", "RERAISE", "RETURN_CONST", "RETURN_VALUE"})
_SKIPPED_OPS = frozenset({"RESUME", "RETURN_GENERATOR"})


class HyFileTracer(FileTracer):
    def __init__(self, filename):
        self.filename = filename

    def source_filename(self):
        return self.filename


class HyFileReporter(FileReporter):
    def __init__(self, filename, data_file):
        super().__init__(filename)
        self.data_file = data_file
        self._measurement = None

    def _measure(self):
        if self._measurement is None:
            source = self.source()
            executable_lines, compile_time_lines, arcs = _forced_measurement(
                self.filename, source
            )
            runtime_lines = _runtime_lines(self.filename, self.data_file)
            lines = executable_lines - (compile_time_lines - runtime_lines)
            arcs = {
                arc
                for arc in arcs
                if (arc[0] == -1 or arc[0] in lines)
                and (arc[1] == -1 or arc[1] in lines)
            }
            self._measurement = lines, arcs
        return self._measurement

    def lines(self):
        return self._measure()[0]

    def arcs(self):
        return self._measure()[1]

    def exit_counts(self):
        counts = collections.Counter()
        for start, _ in self.arcs():
            if start > 0:
                counts[start] += 1
        return dict(counts)

class HyCoveragePlugin(CoveragePlugin):
    def __init__(self):
        self.data_file = ".coverage"

    def configure(self, config):
        data_file = config.get_option("run:data_file")
        if data_file:
            self.data_file = os.path.abspath(data_file)

    def file_tracer(self, filename):
        if filename.endswith(".hy"):
            return HyFileTracer(filename)
        return None

    def file_reporter(self, filename):
        return HyFileReporter(filename, self.data_file)

    def dynamic_context(self, frame):
        if expansion_active():
            return COMPILE_TIME_CONTEXT
        return None


def coverage_init(reg, options):
    plugin = HyCoveragePlugin()
    reg.add_configurer(plugin)
    reg.add_file_tracer(plugin)
    reg.add_dynamic_context(plugin)


def _runtime_lines(filename, data_file):
    data = CoverageData(data_file, read_only=True)
    data.read()
    contexts = data.contexts_by_lineno(filename)
    return {
        line
        for line, line_contexts in contexts.items()
        if any(context != COMPILE_TIME_CONTEXT for context in line_contexts)
    }


def _forced_measurement(filename, source):
    compile_time_lines = set()
    forced_lines = set()
    module_name = "_hy_coverage_" + uuid.uuid4().hex
    module = types.ModuleType(module_name)
    module.__file__ = filename

    def trace(frame, event, arg):
        if event == "line" and frame.f_code.co_filename == filename:
            forced_lines.add(frame.f_lineno)
            if expansion_active():
                compile_time_lines.add(frame.f_lineno)
        return trace

    previous_module = sys.modules.get(module_name)
    sys.modules[module_name] = module
    previous_trace = sys.gettrace()
    sys.settrace(trace)
    try:
        try:
            tree = read_many(source, filename=filename)
            ast_tree = hy_compile(
                tree, module, filename=filename, source=source, import_stdlib=True
            )
        finally:
            sys.settrace(previous_trace)
        code = compile(ast_tree, filename, "exec")
    finally:
        if previous_module is None:
            sys.modules.pop(module_name, None)
        else:
            sys.modules[module_name] = previous_module

    line_count = len(source.splitlines())
    forced_lines = {line for line in forced_lines if 0 < line <= line_count}
    compile_time_lines &= forced_lines
    for code_object in _walk_code(code):
        forced_lines.update(
            line
            for _, line in dis.findlinestarts(code_object)
            if line is not None and 0 < line <= line_count
        )
    arcs = set()
    for code_object in _walk_code(code):
        arcs.update(_code_arcs(code_object, forced_lines))
    return forced_lines, compile_time_lines, arcs


def _code_arcs(code, lines):
    line_starts = sorted(dis.findlinestarts(code))
    instructions = list(dis.get_instructions(code))

    def line_at(offset):
        line = None
        for start, candidate in line_starts:
            if start > offset:
                break
            if candidate is not None:
                line = candidate
        return line

    arcs = set()
    first_line = None
    for instruction in instructions:
        if instruction.opname in _SKIPPED_OPS:
            continue
        line = line_at(instruction.offset)
        if line is not None and line > 0 and line in lines:
            first_line = line
            break
    if first_line is not None:
        arcs.add((-1, first_line))

    for index, instruction in enumerate(instructions):
        if instruction.opname in _SKIPPED_OPS:
            continue
        current = line_at(instruction.offset)
        if current is None or current <= 0 or current not in lines:
            continue
        next_instruction = instructions[index + 1] if index + 1 < len(instructions) else None
        next_line = line_at(next_instruction.offset) if next_instruction else None
        if instruction.opname in _RETURN_OPS:
            arcs.add((current, -1))
            continue
        if instruction.opcode in dis.hasjabs or instruction.opcode in dis.hasjrel:
            target = line_at(instruction.argval)
            if target is not None and target > 0 and target in lines and target != current:
                arcs.add((current, target))
            if (
                instruction.opname not in _UNCONDITIONAL_JUMPS
                and next_instruction is not None
                and next_line is not None
                and next_line > 0
                and next_line in lines
                and next_line != current
            ):
                arcs.add((current, next_line))
            continue
        if (
            next_instruction is not None
            and next_line is not None
            and next_line > 0
            and next_line in lines
            and next_line != current
        ):
            arcs.add((current, next_line))
    return arcs


def _walk_code(code):
    yield code
    for constant in code.co_consts:
        if isinstance(constant, types.CodeType):
            yield from _walk_code(constant)
