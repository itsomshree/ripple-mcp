import textwrap

import pytest

from ripple.graph.schema import ParsedFile
from ripple.parsers.python_parser import parse_python_source

PATH = "app/mod.py"


def parse(src: str):
    return parse_python_source(textwrap.dedent(src).lstrip("\n"), PATH)


def params(r):
    return sorted(
        (p.scope_id.partition("::")[2], p.var, p.expr, p.line) for p in r.params
    )


@pytest.mark.parametrize(
    "ann, expr",
    [
        ("Base", "Base"),
        ("m.Base", "m.Base"),
        ("Optional[Base]", "Base"),
        ("typing.Optional[m.Base]", "m.Base"),
        ("Base | None", "Base"),
        ("None | Base", "Base"),
        ('"Base"', "Base"),
        ('Optional["Base"]', "Base"),
        ('"Base | None"', "Base"),
    ],
)
def test_annotation_forms(ann, expr):
    r = parse(f"def f(x: {ann}): ...\n")
    assert params(r) == [("f", "x", expr, 1)]


@pytest.mark.parametrize(
    "ann",
    [
        "A | B",
        "Optional[A | B]",
        "list[Base]",
        "type[Base]",
        "Callable[[], Base]",
        "None",
        '"A | B"',
        '"not valid("',
    ],
)
def test_unsupported_annotations_record_nothing(ann):
    assert params(parse(f"def f(x: {ann}): ...\n")) == []


def test_unannotated_parameters_are_ignored():
    assert params(parse("def f(x, y=1): ...\n")) == []


def test_all_positional_kinds_defaults_and_lines():
    r = parse("""
        def f(
            a: A,
            /,
            b: B = None,
            *rest: C,
            c: D | None = None,
            **opts: E,
        ): ...
        """)
    assert params(r) == [("f", "a", "A", 2), ("f", "b", "B", 4), ("f", "c", "D", 6)]


def test_varargs_and_kwargs_are_skipped():
    assert params(parse("def f(*a: Base, **k: Base): ...\n")) == []


def test_self_and_cls_are_skipped_but_other_parameters_of_methods_count():
    r = parse("""
        class C:
            def m(self, x: Base): ...
            @classmethod
            def k(cls, y: Base): ...
        """)
    assert params(r) == [("C.k", "y", "Base", 4), ("C.m", "x", "Base", 2)]


def test_async_functions_record_parameters():
    assert params(parse("async def f(x: Base): ...\n")) == [("f", "x", "Base", 1)]


def test_nested_functions_have_their_own_scopes():
    r = parse("""
        def outer(a: A):
            def inner(a: B): ...
        """)
    assert params(r) == [("outer", "a", "A", 1), ("outer.inner", "a", "B", 2)]


def test_rebound_parameters_are_dropped():
    r = parse("""
        def a(x: Base):
            x = other()

        def b(x: Base, items):
            for x in items: ...

        def c(x: Base):
            with open("f") as x: ...

        def d(x: Base):
            return x
        """)
    assert params(r) == [("d", "x", "Base", 10)]


def test_owner_ids_use_the_function_id():
    r = parse("def f(x: Base): ...\n")
    assert r.params[0].scope_id == f"{PATH}::f"


def test_syntax_error_has_no_params():
    assert parse("def broken(x: Base:\n").params == []


def test_new_field_defaults_to_empty():
    assert ParsedFile(path="x.py").params == []
