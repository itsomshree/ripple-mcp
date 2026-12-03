import textwrap

import pytest

from ripple.graph.schema import ParsedFile
from ripple.parsers.python_parser import parse_python_source

PATH = "app/mod.py"


def parse(src: str):
    return parse_python_source(textwrap.dedent(src).lstrip("\n"), PATH)


def containers(r):
    return sorted((c.scope_id, c.var, c.elem, c.line) for c in r.containers)


def items(r):
    return sorted(
        (i.scope_id, i.var, i.ctor, i.line) for i in r.instances if i.via == "item"
    )


@pytest.mark.parametrize(
    "ann, elem",
    [
        ("dict[str, Base]", "Base"),
        ("Dict[str, Base]", "Base"),
        ("typing.Dict[str, m.Base]", "m.Base"),
        ("Mapping[str, Base]", "Base"),
        ("dict[str, Base | None]", "Base"),
        ("dict[str, Optional[Base]]", "Base"),
        ("Optional[dict[str, Base]]", "Base"),
        ("dict[str, Base] | None", "Base"),
        ("list[Base]", "Base"),
        ("Sequence[Base]", "Base"),
        ("set[Base]", "Base"),
        ("tuple[Base, ...]", "Base"),
    ],
)
def test_element_type(ann, elem):
    assert containers(parse(f"REG: {ann} = {{}}\n")) == [(PATH, "REG", elem, 1)]


@pytest.mark.parametrize(
    "ann",
    [
        "dict",
        "dict[str]",
        "dict[str, A | B]",
        "dict[str, type[Base]]",
        "list[A, B]",
        "tuple[A, B]",
        "Callable[[int], Base]",
    ],
)
def test_unsupported_annotations_record_nothing(ann):
    assert containers(parse(f"REG: {ann} = {{}}\n")) == []


def test_unannotated_and_valueless_names_are_not_containers():
    r = parse("""
        A = {"a": make()}
        B: dict[str, Base]
        """)
    assert r.containers == []


def test_a_rebound_container_is_dropped():
    r = parse("""
        REG: dict[str, Base] = {}
        REG = {}
        """)
    assert r.containers == []


def test_function_local_containers_are_scoped_to_the_function():
    r = parse("""
        def f():
            local: list[Base] = []
        """)
    assert containers(r) == [(f"{PATH}::f", "local", "Base", 2)]


def test_subscript_assignments_are_item_refs():
    r = parse("""
        def f(name):
            m = REG[name]
            n = REG[name].inner
            k = a.b[0]
            s = items[1:2]
        """)
    f = f"{PATH}::f"
    assert items(r) == [(f, "k", "a.b", 4), (f, "m", "REG", 2)]


def test_get_stays_a_call_ref_for_the_resolver_to_interpret():
    r = parse("def f(n):\n    m = REG.get(n)\n")
    assert items(r) == []
    (ref,) = r.instances
    assert (ref.via, ref.ctor) == ("call", "REG.get")


def test_a_rebound_subscript_name_is_not_a_ref():
    r = parse("""
        def f(a, b):
            m = REG[a]
            m = REG[b]
        """)
    assert items(r) == []


def test_new_field_defaults_to_empty():
    assert ParsedFile(path="x.py").containers == []
