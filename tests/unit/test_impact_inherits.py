import textwrap

from ripple.analysis.impact import CodeGraphView, impact
from ripple.analysis.risk import assess_risk
from ripple.graph.builder import GraphBuilder
from ripple.parsers.python_parser import parse_python_source


def src_of(text: str) -> str:
    return textwrap.dedent(text).lstrip("\n")


def view_of(files: dict[str, str]) -> CodeGraphView:
    b = GraphBuilder()
    for path, text in files.items():
        b.add(parse_python_source(src_of(text), path))
    return CodeGraphView(b.build())


def hops(entries):
    return {e.node.id: e.hops for e in entries}


def run(v: CodeGraphView, node_id: str, **kw):
    return impact(v, [v.node(node_id)], **kw)


def test_a_base_reaches_its_direct_subclasses():
    v = view_of({"m.py": "class Base: ...\nclass A(Base): ...\nclass B(Base): ...\n"})
    r = run(v, "m.py::Base")
    assert hops(r.classes) == {"m.py::A": 1, "m.py::B": 1}


def test_chains_reach_further_subclasses_one_hop_at_a_time():
    v = view_of({"m.py": "class A: ...\nclass B(A): ...\nclass C(B): ...\n"})
    assert hops(run(v, "m.py::A").classes) == {"m.py::B": 1, "m.py::C": 2}
    assert hops(run(v, "m.py::B").classes) == {"m.py::C": 1}


def test_subclass_users_and_their_tests_are_reached_through_it():
    v = view_of(
        {
            "app/__init__.py": "",
            "app/m.py": "class Base: ...\nclass A(Base): ...\n",
            "app/use.py": "from app.m import A\ndef build():\n    return A()\n",
            "tests/test_use.py": (
                "from app.use import build\ndef test_build():\n    build()\n"
            ),
        }
    )
    r = run(v, "app/m.py::Base")
    assert hops(r.classes) == {"app/m.py::A": 1}
    assert hops(r.functions) == {"app/use.py::build": 2}
    assert hops(r.tests) == {"tests/test_use.py::test_build": 3}


def test_a_subclass_in_a_test_file_is_listed_with_tests_not_classes():
    v = view_of(
        {
            "app/base.py": "class Base: ...\n",
            "tests/fakes.py": "from app.base import Base\nclass Fake(Base): ...\n",
        }
    )
    r = run(v, "app/base.py::Base")
    assert r.classes == []
    assert hops(r.tests) == {"tests/fakes.py::Fake": 1}


def test_an_inheritance_cycle_terminates_and_never_reports_the_start():
    v = view_of({"m.py": "class A(B): ...\nclass B(A): ...\n"})
    assert hops(run(v, "m.py::A").classes) == {"m.py::B": 1}


def test_fan_in_counts_source_subclasses_but_not_test_fakes():
    v = view_of(
        {
            "app/base.py": (
                "class Base: ...\n"
                "class A(Base): ...\nclass B(Base): ...\nclass C(Base): ...\n"
            ),
            "tests/fakes.py": "from app.base import Base\nclass Fake(Base): ...\n",
        }
    )
    a = assess_risk(v, run(v, "app/base.py::Base"))
    assert {f.name: f.raw for f in a.factors}["fan_in"] == 3
