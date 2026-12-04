import textwrap

import pytest

from ripple.graph.schema import ParsedFile
from ripple.parsers.python_parser import parse_python_source

PATH = "app/mod.py"


def parse(src: str):
    return parse_python_source(textwrap.dedent(src).lstrip("\n"), PATH)


def rows(r):
    return sorted(
        (x.owner_id.partition("::")[2], x.kind, x.expr, x.line) for x in r.returns
    )


@pytest.mark.parametrize(
    "ann, expr",
    [
        ("Base", "Base"),
        ("m.Base", "m.Base"),
        ("Optional[Base]", "Base"),
        ("Base | None", "Base"),
        ("None | Base", "Base"),
    ],
)
def test_declared_return_type(ann, expr):
    r = parse(f"def f() -> {ann}:\n    return make()\n")
    assert rows(r) == [("f", "annotation", expr, 1)]


@pytest.mark.parametrize("ann", ["A | B", "list[Base]", "None", "Callable[[], Base]"])
def test_unsupported_declared_types_are_other(ann):
    r = parse(f"def f() -> {ann}:\n    return make()\n")
    assert rows(r) == [("f", "other", "", 1)]


def test_a_declared_type_wins_over_the_body():
    r = parse("""
        def f() -> Base:
            return Other()
        """)
    assert [(k, e) for _, k, e, _ in rows(r)] == [("annotation", "Base")]


def test_inferred_returns_by_kind():
    r = parse("""
        def a():
            m = REG.get(1)
            return m

        def b():
            return Model(1)

        def c(k):
            return REG[k]

        def d(k):
            return REG.get(k)
        """)
    assert rows(r) == [
        ("a", "name", "m", 3),
        ("b", "call", "Model", 6),
        ("c", "item", "REG", 9),
        ("d", "call", "REG.get", 12),
    ]


def test_bare_and_none_returns_are_ignored():
    r = parse("""
        def f(x):
            if x:
                return
            if x > 1:
                return None
            return Model()
        """)
    assert [(k, e) for _, k, e, _ in rows(r)] == [("call", "Model")]


def test_repeated_returns_are_deduplicated_keeping_the_first_line():
    r = parse("""
        def f(x):
            if x:
                return Model()
            return Model()
        """)
    assert rows(r) == [("f", "call", "Model", 3)]


def test_disagreeing_returns_are_both_recorded():
    r = parse("""
        def f(x):
            if x:
                return A()
            return B()
        """)
    assert [(k, e) for _, k, e, _ in rows(r)] == [("call", "A"), ("call", "B")]


@pytest.mark.parametrize(
    "expr", ["a.b", "{}", "make().x", "a if c else b", "x[1:2]", "[m]", "self"]
)
def test_unnameable_expressions_are_other_or_a_plain_name(expr):
    r = parse(f"def f(a, b, c, x, m, self):\n    return {expr}\n")
    (row,) = rows(r)
    assert row[1] in ("other", "name")
    assert (row[1] == "name") == (expr == "self")


def test_nested_functions_own_their_returns():
    r = parse("""
        def outer():
            def inner():
                return A()
            return B()
        """)
    assert rows(r) == [
        ("outer", "call", "B", 4),
        ("outer.inner", "call", "A", 3),
    ]


def test_methods_use_dotted_owner_ids():
    r = parse("""
        class C:
            def m(self):
                return Model()
        """)
    assert r.returns[0].owner_id == f"{PATH}::C.m"


def test_generators_are_other():
    r = parse("""
        def gen():
            yield 1
            return Model()
        """)
    assert [(k, e) for _, k, e, _ in rows(r)] == [("other", "")]


def test_async_functions_record_nothing():
    r = parse("""
        async def f() -> Base:
            return Model()
        """)
    assert r.returns == []


def test_functions_that_return_no_value_record_nothing():
    r = parse("def f():\n    pass\n")
    assert r.returns == []


def test_syntax_error_has_no_returns():
    assert parse("def broken(:\n").returns == []


def test_new_field_defaults_to_empty():
    assert ParsedFile(path="x.py").returns == []
