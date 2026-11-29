import pytest

from hy import expansion_active
from hy.compiler import HyASTCompiler
from hy.errors import HyMacroExpansionError
from hy.macros import macro, macroexpand
from hy.models import Integer
from hy.reader import read
from hy.reader.hy_reader import HyReader


seen = []


@macro("expansion-probe")
def expansion_probe():
    seen.append(("macro", expansion_active()))
    helper()
    return Integer(1)


def helper():
    seen.append(("helper", expansion_active()))


@macro("expansion-inner")
def expansion_inner():
    seen.append(("inner", expansion_active()))
    return Integer(2)


@macro("expansion-outer")
def expansion_outer():
    seen.append(("outer", expansion_active()))
    return macroexpand(read("(expansion-inner)"), __name__, HyASTCompiler(__name__))


@macro("expansion-error")
def expansion_error():
    seen.append(("error", expansion_active()))
    raise ValueError("boom")


def test_macro_expansion_is_active():
    seen.clear()
    result = macroexpand(read("(expansion-probe)"), __name__, HyASTCompiler(__name__))
    assert result == Integer(1)
    assert seen == [("macro", True), ("helper", True)]
    assert expansion_active() is False


def test_nested_macro_expansion_restores_context():
    seen.clear()
    result = macroexpand(read("(expansion-outer)"), __name__, HyASTCompiler(__name__))
    assert result == Integer(2)
    assert seen == [("outer", True), ("inner", True)]
    assert expansion_active() is False


def test_reader_macro_expansion_is_active():
    seen.clear()

    def reader_probe(reader, key):
        seen.append(("reader", expansion_active()))
        return Integer(3)

    reader = HyReader()
    reader.reader_macros["probe"] = reader_probe
    assert read("#probe", reader=reader) == Integer(3)
    assert seen == [("reader", True)]
    assert expansion_active() is False


def test_expansion_context_is_restored_after_error():
    seen.clear()
    with pytest.raises(HyMacroExpansionError):
        macroexpand(read("(expansion-error)"), __name__, HyASTCompiler(__name__))
    assert seen == [("error", True)]
    assert expansion_active() is False
