"""Coverage of one uploaded file, inside the child process (docs/COVERAGE_DESIGN.md §3, §8.2).
Loaded by py_driver_template.py. Standard library only. The bytecode rules are those of
CPython 3.12.

`analyze(path)` lists what can be covered; it compiles the file but never runs it.
`start(path, out)` records what runs, one line per first occurrence, appended to `out` at once,
so the records survive a crash or a kill:

    L <line>
    B <lineno> <col> <end_lineno> <end_col> <opname> n|j      (n: fell through, j: jumped)

A branch is the pair (source span, loop or condition): `while` compiles its test twice with the
same span. A chained comparison (`0 < x < 9`) and some `match` patterns instead test one span
several times in a row; falling through all but the last of those jumps proves nothing about the
span, so it is not recorded.
"""
import ast
import bisect
import dis
import os
import sys

CONDITIONAL = {"POP_JUMP_IF_FALSE", "POP_JUMP_IF_TRUE", "POP_JUMP_IF_NONE",
               "POP_JUMP_IF_NOT_NONE", "FOR_ITER"}
LOOP = "FOR_ITER"


def _span(x):
    """((line, column), (end line, end column)) of an AST node or of bytecode positions."""
    return (x.lineno, x.col_offset), (x.end_lineno, x.end_col_offset)


def _walk(code):
    yield code
    for const in code.co_consts:
        if hasattr(const, "co_code"):
            yield from _walk(const)


def _leaves(test):
    """The sub-expressions of a condition that the compiler turns into jumps of their own."""
    if isinstance(test, ast.BoolOp):
        for value in test.values:
            yield from _leaves(value)
    elif isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not):
        yield from _leaves(test.operand)
    elif isinstance(test, ast.IfExp):
        yield from _leaves(test.body)
        yield from _leaves(test.orelse)
    else:
        yield test


class _Decisions:
    """Where in the source a conditional jump counts as a branch."""

    def __init__(self, tree):
        regions = []            # jumps inside one of these spans count
        self.chains = {}        # span of a chained comparison used as a condition -> operators
        self.patterns = set()   # spans of `match` patterns
        condition_chains, all_chains, boolean_values = set(), set(), set()
        for node in ast.walk(tree):
            tests = []
            if isinstance(node, (ast.If, ast.While, ast.IfExp)):
                tests = [node.test]
            elif isinstance(node, (ast.For, ast.AsyncFor)):
                regions.append(_span(node.iter))
            elif isinstance(node, ast.comprehension):
                regions.append(_span(node.iter))
                tests = list(node.ifs)
            elif isinstance(node, ast.match_case):
                regions.append(_span(node.pattern))
                if node.guard:
                    tests = [node.guard]
            if isinstance(node, ast.pattern):
                self.patterns.add(_span(node))
            if isinstance(node, ast.Compare) and len(node.ops) > 1:
                all_chains.add(_span(node))
            # Jumps positioned on a whole `a and b` exist only where its value is used: in a
            # condition the compiler jumps on the operands instead.
            if isinstance(node, ast.BoolOp):
                boolean_values.add(_span(node))
            for test in tests:
                regions.append(_span(test))
                for leaf in _leaves(test):
                    if isinstance(leaf, ast.Compare) and len(leaf.ops) > 1:
                        condition_chains.add(_span(leaf))
                        self.chains[_span(leaf)] = len(leaf.ops)
        # An expression whose value is used (not branched on) is not a decision.
        self.values = (all_chains - condition_chains) | boolean_values
        regions.sort()
        self._starts = [start for start, _ in regions]
        self._reach = []        # furthest end among the regions up to each one
        for _, end in regions:
            self._reach.append(max(end, self._reach[-1]) if self._reach else end)

    def counts(self, instruction):
        if None in instruction.positions:
            return False
        start, end = _span(instruction.positions)
        index = bisect.bisect_right(self._starts, start)
        if not (index > 0 and self._reach[index - 1] >= end):
            return False
        # a loop over `a or b` is still a loop
        return instruction.opname == LOOP or (start, end) not in self.values

    def intermediate(self, instructions):
        """Offsets of the jumps that are followed by another test of the same span."""
        by_span = {}
        for position, instruction in enumerate(instructions):
            name = instruction.opname
            if name in CONDITIONAL and name != LOOP and None not in instruction.positions:
                by_span.setdefault(_span(instruction.positions), []).append(position)
        found = set()
        for span, where in by_span.items():
            if span in self.chains:
                size = self.chains[span]
                if len(where) % size:           # unexpected layout: trust only the last one
                    size = len(where)
                found.update(instructions[p].offset for i, p in enumerate(where)
                             if i % size != size - 1)
            elif span in self.patterns:
                for first, second in zip(where, where[1:]):
                    # nothing but the pattern itself lies between the two tests
                    if all(_inside(i.positions, span) for i in instructions[first + 1:second]):
                        found.add(instructions[first].offset)
        return found


def _inside(positions, span):
    if positions is None or None in positions:
        return True
    start, end = _span(positions)
    return span[0] <= start and end <= span[1]


def _read(path):
    with open(path, "rb") as fh:
        return fh.read()


def analyze(path):
    """{"lines": [...], "branches": [[lineno, col, end_lineno, end_col, is_loop], ...]}"""
    source = _read(path)
    code = compile(source, path, "exec", dont_inherit=True, optimize=0)
    decisions = _Decisions(ast.parse(source))
    lines, branches = set(), set()
    for part in _walk(code):
        lines.update(line for _, _, line in part.co_lines() if line)
        for instruction in dis.get_instructions(part):
            if instruction.opname in CONDITIONAL and decisions.counts(instruction):
                (a, b), (c, d) = _span(instruction.positions)
                branches.add((a, b, c, d, instruction.opname == LOOP))
    return {"lines": sorted(lines), "branches": sorted(branches)}


def start(path, out):
    """Call right before the dev module is loaded."""
    fd = os.open(out, os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, "O_BINARY", 0))
    decisions = _Decisions(ast.parse(_read(path)))
    monitoring, tool = sys.monitoring, sys.monitoring.COVERAGE_ID
    disable = monitoring.DISABLE
    tables, seen, known = {}, {}, set()

    def write(record):
        try:
            os.write(fd, record)
        except OSError:     # the dev code closed the file: never disturb the run itself
            pass

    def on_line(code, line):
        if code.co_filename == path:
            write(b"L %d\n" % line)
        return disable

    def on_branch(code, offset, destination):
        key = (id(code), offset, destination)
        if key in known:
            return None
        if code.co_filename != path:
            return disable
        table = tables.get(id(code))
        if table is None:       # keeps `code` alive, so id() stays unique
            instructions = list(dis.get_instructions(code))
            following = {a.offset: (a, b.offset) for a, b in zip(instructions, instructions[1:])}
            table = tables[id(code)] = (code, following, decisions.intermediate(instructions))
        known.add(key)
        if offset not in table[1]:
            return disable
        instruction, following = table[1][offset]
        fell_through = destination == following
        positions = instruction.positions
        if None not in positions and not (fell_through and offset in table[2]):
            write(b"B %d %d %d %d %s %s\n" % (
                positions.lineno, positions.col_offset, positions.end_lineno,
                positions.end_col_offset, instruction.opname.encode(),
                b"n" if fell_through else b"j"))
        # Both directions seen: no further calls for this instruction.
        if seen.setdefault((id(code), offset), destination) != destination:
            return disable
        return None

    monitoring.use_tool_id(tool, "utest")
    monitoring.register_callback(tool, monitoring.events.LINE, on_line)
    monitoring.register_callback(tool, monitoring.events.BRANCH, on_branch)
    monitoring.set_events(tool, monitoring.events.LINE | monitoring.events.BRANCH)
