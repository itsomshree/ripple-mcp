import textwrap

from ripple.graph.builder import CodeGraph, GraphBuilder
from ripple.graph.schema import EdgeType
from ripple.graph.schema import UnresolvedReason as R
from ripple.parsers.python_parser import parse_python_source


def build(files: dict[str, str]) -> CodeGraph:
    builder = GraphBuilder()
    for path, text in files.items():
        builder.add(parse_python_source(textwrap.dedent(text).lstrip("\n"), path))
    return builder.build()


def calls_from(g: CodeGraph, src: str) -> set[str]:
    return {e.dst for e in g.edges_of(EdgeType.CALLS) if e.src == src}


def unresolved(g: CodeGraph) -> dict[tuple[str, str], R]:
    return {(u.caller_id, u.target): u.reason for u in g.unresolved}


BASE = "class Base:\n    def run(self): ...\n\n"
RUN = "app.py::Base.run"


def mod(extra: str) -> dict[str, str]:
    return {"app.py": BASE + textwrap.dedent(extra)}


def test_typed_parameter_resolves_the_method():
    g = build(mod("def f(b: Base):\n    b.run()\n"))
    assert calls_from(g, "app.py::f") == {RUN}
    assert unresolved(g) == {}


def test_optional_and_string_annotations_resolve():
    g = build(
        mod("""
        def a(b: Base | None):
            b.run()

        def c(b: Optional[Base]):
            b.run()

        def d(b: "Base"):
            b.run()
        """)
    )
    for fn in "acd":
        assert calls_from(g, f"app.py::{fn}") == {RUN}


def test_parameter_reaches_overrides_and_inherited_methods():
    g = build(
        {
            "app.py": """
            class Base:
                def run(self): ...
                def save(self): ...

            class A(Base):
                def run(self): ...

            class B(Base): ...

            def f(b: Base):
                b.run()

            def g(b: B):
                b.save()
            """
        }
    )
    assert calls_from(g, "app.py::f") == {RUN, "app.py::A.run"}
    assert calls_from(g, "app.py::g") == {"app.py::Base.save"}


def test_cross_file_annotation_forms():
    g = build(
        {
            "app/__init__.py": "",
            "app/base.py": "class Base:\n    def run(self): ...\n",
            "a.py": "from app.base import Base\ndef f(b: Base):\n    b.run()\n",
            "b.py": "import app.base\ndef f(b: app.base.Base):\n    b.run()\n",
            "c.py": "import app.base as m\ndef f(b: m.Base):\n    b.run()\n",
            "d.py": "from app.base import Base as B\ndef f(b: B):\n    b.run()\n",
            "e.py": "from app import base\ndef f(b: base.Base):\n    b.run()\n",
        }
    )
    for x in "abcde":
        assert calls_from(g, f"{x}.py::f") == {"app/base.py::Base.run"}


def test_annotation_reexported_through_a_package_init():
    g = build(
        {
            "pkg/__init__.py": "from .base import Base\n",
            "pkg/base.py": "class Base:\n    def run(self): ...\n",
            "x.py": "from pkg import Base\ndef f(b: Base):\n    b.run()\n",
        }
    )
    assert calls_from(g, "x.py::f") == {"pkg/base.py::Base.run"}


def test_methods_and_keyword_only_parameters():
    g = build(
        mod("""
        class C:
            def m(self, b: Base):
                b.run()

            def n(self, *, b: Base):
                b.run()
        """)
    )
    assert calls_from(g, "app.py::C.m") == {RUN}
    assert calls_from(g, "app.py::C.n") == {RUN}


def test_calling_a_typed_parameter_targets_dunder_call():
    g = build(
        {
            "app.py": """
            class Limiter:
                def __init__(self, n): ...
                def __call__(self): ...

            def f(lim: Limiter):
                lim()
            """
        }
    )
    assert calls_from(g, "app.py::f") == {"app.py::Limiter.__call__"}


# what must not resolve
def test_unsupported_annotations_stay_unresolved():
    g = build(
        mod("""
        class Other:
            def run(self): ...

        def a(x: Base | Other):
            x.run()

        def b(x: list[Base]):
            x.run()

        def c(x: type[Base]):
            x.run()

        def d(x):
            x.run()
        """)
    )
    u = unresolved(g)
    for fn in "abcd":
        assert calls_from(g, f"app.py::{fn}") == set()
        assert u[(f"app.py::{fn}", "x.run")] == R.UNKNOWN_RECEIVER


def test_external_annotation_is_reported_external():
    g = build(
        {
            "app.py": """
            from fastapi.security import HTTPBearer

            def f(b: HTTPBearer):
                b.verify()
            """
        }
    )
    assert unresolved(g)[("app.py::f", "b.verify")] == R.EXTERNAL


def test_a_function_named_in_an_annotation_is_not_a_factory():
    g = build(
        mod("""
        def make() -> Base: ...

        def f(x: make):
            x.run()
        """)
    )
    assert calls_from(g, "app.py::f") == set()
    assert unresolved(g)[("app.py::f", "x.run")] == R.UNKNOWN_RECEIVER


def test_missing_members_on_a_typed_parameter():
    g = build(mod("def f(p: Base):\n    p.nope()\n    p.attr.run()\n"))
    u = unresolved(g)
    assert u[("app.py::f", "p.nope")] == R.NOT_FOUND
    assert u[("app.py::f", "p.attr.run")] == R.UNKNOWN_RECEIVER


def test_a_rebound_parameter_is_not_typed():
    g = build(
        mod("""
        def f(b: Base, items):
            for b in items:
                b.run()
        """)
    )
    assert calls_from(g, "app.py::f") == set()
    assert unresolved(g)[("app.py::f", "b.run")] == R.UNKNOWN_RECEIVER


def test_a_protocol_parameter_links_the_protocols_own_stub_only():
    g = build(
        {
            "app.py": """
            from typing import Protocol

            class View(Protocol):
                def edges(self): ...

            class Impl:
                def edges(self): ...

            def f(v: View):
                v.edges()
            """
        }
    )
    assert calls_from(g, "app.py::f") == {"app.py::View.edges"}


# scoping
def test_a_typed_parameter_shadows_a_module_instance():
    g = build(
        {
            "app.py": """
            class A:
                def run(self): ...

            class B:
                def run(self): ...

            x = A()

            def f(x: B):
                x.run()

            def g():
                x.run()
            """
        }
    )
    assert calls_from(g, "app.py::f") == {"app.py::B.run"}
    assert calls_from(g, "app.py::g") == {"app.py::A.run"}


def test_closures_see_the_enclosing_typed_parameter_and_inner_ones_shadow_it():
    g = build(
        mod("""
        def outer(b: Base):
            def inner():
                b.run()

            def other(b):
                b.run()
        """)
    )
    assert calls_from(g, "app.py::outer.inner") == {RUN}
    assert calls_from(g, "app.py::outer.other") == set()


def test_the_annotation_resolves_in_the_enclosing_scope():
    g = build(
        {
            "app.py": """
            def outer():
                class Local:
                    def run(self): ...

                def inner(x: Local):
                    x.run()
            """
        }
    )
    assert calls_from(g, "app.py::outer.inner") == {"app.py::outer.Local.run"}


def test_a_parameter_named_like_its_own_class_terminates():
    build(mod("def f(Base: Base):\n    Base.run()\n"))


def test_test_functions_with_typed_parameters_cover_the_target():
    g = build(
        {
            "app/__init__.py": "",
            "app/svc.py": "class Svc:\n    def get(self): ...\n",
            "tests/test_svc.py": (
                "from app.svc import Svc\ndef test_get(svc: Svc):\n    svc.get()\n"
            ),
        }
    )
    tests = {(e.src, e.dst) for e in g.edges_of(EdgeType.TESTS)}
    assert ("tests/test_svc.py::test_get", "app/svc.py::Svc.get") in tests


def test_rebuilds_are_deterministic():
    files = mod("def f(b: Base):\n    b.run()\n")
    assert build(files).edges == build(files).edges
