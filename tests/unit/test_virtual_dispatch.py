import textwrap

from ripple.graph.builder import CodeGraph, GraphBuilder
from ripple.graph.schema import EdgeType
from ripple.parsers.python_parser import parse_python_source


def src_of(text: str) -> str:
    return textwrap.dedent(text).lstrip("\n")


def build(files: dict[str, str]) -> CodeGraph:
    builder = GraphBuilder()
    for path, text in files.items():
        builder.add(parse_python_source(src_of(text), path))
    return builder.build()


def calls_from(g: CodeGraph, src: str) -> set[str]:
    return {e.dst for e in g.edges_of(EdgeType.CALLS) if e.src == src}


def assert_no_dangling(g: CodeGraph) -> None:
    for e in g.edges:
        assert e.src in g.nodes and e.dst in g.nodes, e


def test_an_instance_call_reaches_the_overrides_but_not_inheriting_subclasses():
    g = build(
        {
            "m.py": """
            class Base:
                def run(self): ...

            class A(Base):
                def run(self): ...

            class B(Base):
                def run(self): ...

            class C(Base): ...

            b = Base()

            def use():
                b.run()
            """
        }
    )
    assert calls_from(g, "m.py::use") == {
        "m.py::Base.run",
        "m.py::A.run",
        "m.py::B.run",
    }
    assert_no_dangling(g)


def test_self_call_in_a_base_reaches_the_subclass_overrides():
    g = build(
        {
            "m.py": """
            class Base:
                def go(self):
                    self.step()

                def step(self): ...

            class A(Base):
                def step(self): ...
            """
        }
    )
    assert calls_from(g, "m.py::Base.go") == {"m.py::Base.step", "m.py::A.step"}


def test_dispatch_starts_at_the_receiver_so_siblings_are_not_reached():
    g = build(
        {
            "m.py": """
            class Base:
                def step(self): ...

            class A(Base):
                def go(self):
                    self.step()

            class B(Base):
                def step(self): ...
            """
        }
    )
    assert calls_from(g, "m.py::A.go") == {"m.py::Base.step"}


def test_an_override_two_levels_down_is_found_through_a_non_overriding_middle():
    g = build(
        {
            "m.py": """
            class Base:
                def run(self): ...

            class A(Base): ...

            class B(A):
                def run(self): ...

            x = Base()

            def use():
                x.run()
            """
        }
    )
    assert calls_from(g, "m.py::use") == {"m.py::Base.run", "m.py::B.run"}


def test_cross_file_overrides():
    g = build(
        {
            "app/__init__.py": "",
            "app/base.py": "class Base:\n    def run(self): ...\n",
            "app/impl.py": (
                "from app.base import Base\nclass Impl(Base):\n    def run(self): ...\n"
            ),
            "app/use.py": (
                "from app.base import Base\nb = Base()\ndef go():\n    b.run()\n"
            ),
        }
    )
    assert calls_from(g, "app/use.py::go") == {
        "app/base.py::Base.run",
        "app/impl.py::Impl.run",
    }


def test_an_explicit_class_call_names_its_implementation():
    g = build(
        {
            "m.py": """
            class Base:
                @staticmethod
                def make(): ...

            class A(Base):
                @staticmethod
                def make(): ...

            def f():
                Base.make()
            """
        }
    )
    assert calls_from(g, "m.py::f") == {"m.py::Base.make"}


def test_calling_an_instance_reaches_overridden_dunder_call():
    g = build(
        {
            "m.py": """
            class Limiter:
                def __call__(self): ...

            class Strict(Limiter):
                def __call__(self): ...

            limiter = Limiter()

            def f():
                limiter()
            """
        }
    )
    assert calls_from(g, "m.py::f") == {
        "m.py::Limiter.__call__",
        "m.py::Strict.__call__",
    }


def test_overrides_in_test_files_are_linked_from_test_callers_only():
    g = build(
        {
            "app/__init__.py": "",
            "app/base.py": (
                "class Base:\n    def run(self): ...\n"
                "b = Base()\n"
                "def use():\n    b.run()\n"
            ),
            "tests/fakes.py": (
                "from app.base import Base\nclass Fake(Base):\n    def run(self): ...\n"
            ),
            "tests/test_x.py": ("from app.base import b\ndef test_x():\n    b.run()\n"),
        }
    )
    assert calls_from(g, "app/base.py::use") == {"app/base.py::Base.run"}
    assert calls_from(g, "tests/test_x.py::test_x") == {
        "app/base.py::Base.run",
        "tests/fakes.py::Fake.run",
    }


def test_an_inheritance_cycle_terminates():
    g = build(
        {
            "m.py": """
            class A(B):
                def run(self): ...

            class B(A):
                def run(self): ...

            a = A()

            def f():
                a.run()
            """
        }
    )
    assert calls_from(g, "m.py::f") == {"m.py::A.run", "m.py::B.run"}


def test_rebuilds_are_deterministic():
    files = {
        "m.py": (
            "class Base:\n    def run(self): ...\n"
            "class A(Base):\n    def run(self): ...\n"
            "class B(Base):\n    def run(self): ...\n"
            "x = Base()\ndef f():\n    x.run()\n"
        )
    }
    assert build(files).edges == build(files).edges
