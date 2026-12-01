import textwrap

from ripple.graph.builder import CodeGraph, GraphBuilder
from ripple.graph.schema import EdgeType
from ripple.parsers.python_parser import parse_python_source


def src_of(text: str) -> str:
    return textwrap.dedent(text).lstrip("\n")


def builder_for(files: dict[str, str]) -> GraphBuilder:
    builder = GraphBuilder()
    for path, text in files.items():
        builder.add(parse_python_source(src_of(text), path))
    return builder


def build(files: dict[str, str]) -> CodeGraph:
    return builder_for(files).build()


def inherits(g: CodeGraph) -> set[tuple[str, str]]:
    return {(e.src, e.dst) for e in g.edges_of(EdgeType.INHERITS)}


def assert_no_dangling(g: CodeGraph) -> None:
    for e in g.edges:
        assert e.src in g.nodes and e.dst in g.nodes, e


def test_same_file_base_and_chain_give_direct_edges_only():
    g = build({"m.py": "class A: ...\nclass B(A): ...\nclass C(B): ...\n"})
    assert inherits(g) == {("m.py::B", "m.py::A"), ("m.py::C", "m.py::B")}
    assert_no_dangling(g)


def test_cross_file_base_forms():
    g = build(
        {
            "pkg/__init__.py": "from .base import Base\n",
            "pkg/base.py": "class Base: ...\n",
            "a.py": "from pkg.base import Base\nclass A(Base): ...\n",
            "b.py": "import pkg.base as pb\nclass B(pb.Base): ...\n",
            "c.py": "from pkg import Base\nclass C(Base): ...\n",
            "d.py": "from pkg.base import Base as Root\nclass D(Root): ...\n",
            "e.py": "import pkg.base\nclass E(pkg.base.Base): ...\n",
        }
    )
    assert inherits(g) == {
        (f"{x}.py::{x.upper()}", "pkg/base.py::Base") for x in "abcde"
    }
    assert_no_dangling(g)


def test_multiple_inheritance_links_every_in_repo_base():
    g = build({"m.py": "class A: ...\nclass B: ...\nclass C(A, B): ...\n"})
    assert inherits(g) == {("m.py::C", "m.py::A"), ("m.py::C", "m.py::B")}


def test_external_bases_make_no_edge():
    g = build(
        {
            "m.py": """
            from pydantic import BaseModel
            from typing import Generic, TypeVar

            T = TypeVar("T")

            class Local: ...
            class M(BaseModel, Local): ...
            class G(Generic[T], Local): ...
            """
        }
    )
    assert inherits(g) == {("m.py::M", "m.py::Local"), ("m.py::G", "m.py::Local")}


def test_nested_class_links_to_its_base():
    g = build({"m.py": "class Base: ...\nclass Outer:\n    class Inner(Base): ...\n"})
    assert inherits(g) == {("m.py::Outer.Inner", "m.py::Base")}


def test_base_cycle_terminates_and_keeps_both_edges():
    g = build({"m.py": "class A(B): ...\nclass B(A): ...\n"})
    assert inherits(g) == {("m.py::A", "m.py::B"), ("m.py::B", "m.py::A")}


def test_a_class_is_never_its_own_base():
    g = build(
        {"m.py": "class Foo: ...\n", "a.py": "from m import Foo\nclass Foo(Foo): ...\n"}
    )
    assert inherits(g) == set()


def test_rebuilds_are_deterministic_and_removing_the_base_clears_the_edge():
    builder = builder_for(
        {"a.py": "from b import B\nclass A(B): ...\n", "b.py": "class B: ...\n"}
    )
    first = builder.build()
    assert inherits(first) == {("a.py::A", "b.py::B")}
    assert builder.build().edges == first.edges

    builder.remove("b.py")
    g = builder.build()
    assert inherits(g) == set()
    assert_no_dangling(g)
