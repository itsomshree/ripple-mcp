import textwrap

from ripple.graph.builder import CodeGraph, GraphBuilder
from ripple.graph.schema import EdgeType
from ripple.graph.schema import UnresolvedReason as R
from ripple.parsers.python_parser import parse_python_source

BASE = "class Base:\n    def run(self): ...\n\n"


def mod(extra: str) -> str:
    return BASE + textwrap.dedent(extra)


def build(files: dict[str, str]) -> CodeGraph:
    builder = GraphBuilder()
    for path, text in files.items():
        builder.add(parse_python_source(textwrap.dedent(text).lstrip("\n"), path))
    return builder.build()


def calls_from(g: CodeGraph, src: str) -> set[str]:
    return {e.dst for e in g.edges_of(EdgeType.CALLS) if e.src == src}


def unresolved(g: CodeGraph) -> dict[tuple[str, str], R]:
    return {(u.caller_id, u.target): u.reason for u in g.unresolved}


RUN = "app.py::Base.run"


# declared types
def test_declared_return_type_resolves():
    g = build(
        {
            "app.py": mod("""
                def make() -> Base:
                    return something()

                def f():
                    m = make()
                    m.run()
                """)
        }
    )
    assert calls_from(g, "app.py::f") == {"app.py::make", RUN}


def test_optional_declared_type_resolves():
    g = build(
        {
            "app.py": mod("""
                def a(k) -> Base | None:
                    ...

                def b(k) -> Optional[Base]:
                    ...

                def f():
                    x = a(1)
                    x.run()
                    y = b(1)
                    y.run()
                """)
        }
    )
    assert calls_from(g, "app.py::f") == {"app.py::a", "app.py::b", RUN}


def test_a_declared_type_wins_over_the_body():
    g = build(
        {
            "app.py": mod("""
                class Other:
                    def run(self): ...

                def make() -> Base:
                    return Other()

                def f():
                    m = make()
                    m.run()
                """)
        }
    )
    assert calls_from(g, "app.py::f") == {"app.py::make", RUN}


def test_unusable_declared_types_stay_unresolved():
    g = build(
        {
            "app.py": mod("""
                from fastapi.security import HTTPBearer

                def a() -> str: ...
                def b() -> HTTPBearer: ...
                def c() -> A | B: ...

                def f():
                    x = a()
                    x.run()
                    y = b()
                    y.verify()
                    z = c()
                    z.run()
                """)
        }
    )
    u = unresolved(g)
    assert u[("app.py::f", "x.run")] == R.UNKNOWN_RECEIVER
    assert u[("app.py::f", "y.verify")] == R.EXTERNAL
    assert u[("app.py::f", "z.run")] == R.UNKNOWN_RECEIVER


# inferred types
def test_returned_constructor_call():
    g = build(
        {
            "app.py": mod("""
                def make():
                    return Base()

                def f():
                    m = make()
                    m.run()
                """)
        }
    )
    assert calls_from(g, "app.py::f") == {"app.py::make", RUN}


def test_returned_container_lookup():
    g = build(
        {
            "app.py": mod("""
                REG: dict[str, Base] = {}

                def pick(k):
                    return REG[k]

                def f():
                    m = pick(1)
                    m.run()
                """)
        }
    )
    assert calls_from(g, "app.py::f") == {"app.py::pick", RUN}


def test_returned_module_level_instance():
    g = build(
        {
            "app.py": mod("""
                LIM = Base()

                def get():
                    return LIM

                def f():
                    m = get()
                    m.run()
                """)
        }
    )
    assert calls_from(g, "app.py::f") == {"app.py::get", RUN}


def test_registry_helper_shape_across_files():
    g = build(
        {
            "app/__init__.py": "",
            "app/ml/__init__.py": "",
            "app/ml/base.py": "class BaseMLModel:\n    def predict(self): ...\n",
            "app/ml/impl.py": (
                "from app.ml.base import BaseMLModel\n"
                "class Impl(BaseMLModel):\n    def predict(self): ...\n"
            ),
            "app/ml/registry.py": (
                "from app.ml.base import BaseMLModel\n"
                "MODEL_REGISTRY: dict[str, BaseMLModel] = {}\n"
            ),
            "app/svc.py": """
                from fastapi import HTTPException
                from app.ml.registry import MODEL_REGISTRY

                def _get_loaded_model(task: str):
                    model = MODEL_REGISTRY.get(task)
                    if model is None:
                        raise HTTPException(status_code=503)
                    return model

                def run_sync(task, data):
                    model = _get_loaded_model(task)
                    return model.predict(data)
                """,
        }
    )
    assert calls_from(g, "app/svc.py::run_sync") == {
        "app/svc.py::_get_loaded_model",
        "app/ml/base.py::BaseMLModel.predict",
        "app/ml/impl.py::Impl.predict",
    }


def test_self_helper_method_returning_an_instance():
    g = build(
        {
            "app.py": mod("""
                class C:
                    def make(self):
                        return Base()

                    def go(self):
                        m = self.make()
                        m.run()
                """)
        }
    )
    assert calls_from(g, "app.py::C.go") == {"app.py::C.make", RUN}


def test_cross_file_aliased_and_qualified_factories():
    g = build(
        {
            "app/__init__.py": "",
            "app/f.py": BASE + "def make():\n    return Base()\n",
            "a.py": "from app.f import make as mk\ndef f():\n    x = mk()\n    x.run()\n",
            "b.py": "import app.f\ndef f():\n    x = app.f.make()\n    x.run()\n",
            "c.py": "from app import f as m\ndef g():\n    x = m.make()\n    x.run()\n",
        }
    )
    target = "app/f.py::Base.run"
    assert target in calls_from(g, "a.py::f")
    assert target in calls_from(g, "b.py::f")
    assert target in calls_from(g, "c.py::g")


def test_a_factory_that_returns_another_factorys_result():
    g = build(
        {
            "app.py": mod("""
                def inner():
                    return Base()

                def outer():
                    return inner()

                def f():
                    m = outer()
                    m.run()
                """)
        }
    )
    assert calls_from(g, "app.py::f") == {"app.py::outer", RUN}


# agreement
def test_agreeing_returns_resolve():
    g = build(
        {
            "app.py": mod("""
                def make(x):
                    if x:
                        return Base()
                    m = Base()
                    return m

                def f():
                    m = make(1)
                    m.run()
                """)
        }
    )
    assert RUN in calls_from(g, "app.py::f")


def test_disagreeing_returns_stay_unresolved():
    g = build(
        {
            "app.py": mod("""
                class Other:
                    def run(self): ...

                def pick(x):
                    if x:
                        return Base()
                    return Other()

                def f():
                    m = pick(1)
                    m.run()
                """)
        }
    )
    assert calls_from(g, "app.py::f") == {"app.py::pick"}
    assert unresolved(g)[("app.py::f", "m.run")] == R.UNKNOWN_RECEIVER


def test_one_unknown_return_makes_the_whole_result_unknown():
    g = build(
        {
            "app.py": mod("""
                def pick(x, other):
                    if x:
                        return Base()
                    return other.thing

                def f():
                    m = pick(1, 2)
                    m.run()
                """)
        }
    )
    assert calls_from(g, "app.py::f") == {"app.py::pick"}


# what must not resolve
def test_celery_delay_result_is_not_the_tasks_return_type():
    g = build(
        {
            "app.py": mod("""
                from celery import shared_task

                @shared_task
                def work():
                    return Base()

                def f():
                    r = work.delay()
                    r.run()
                """)
        }
    )
    assert calls_from(g, "app.py::f") == {"app.py::work"}
    assert unresolved(g)[("app.py::f", "r.run")] == R.UNKNOWN_RECEIVER


def test_async_and_generator_factories_are_not_resolved():
    g = build(
        {
            "app.py": mod("""
                async def a() -> Base:
                    return Base()

                def gen():
                    yield Base()

                def f():
                    x = a()
                    x.run()
                    y = gen()
                    y.run()
                """)
        }
    )
    assert calls_from(g, "app.py::f") == {"app.py::a", "app.py::gen"}


def test_returning_a_parameter_or_nothing_is_unknown():
    g = build(
        {
            "app.py": mod("""
                def ident(m):
                    return m

                def nothing():
                    pass

                def f():
                    x = ident(Base())
                    x.run()
                    y = nothing()
                    y.run()
                """)
        }
    )
    assert RUN not in calls_from(g, "app.py::f")


def test_return_cycles_terminate():
    g = build(
        {
            "app.py": mod("""
                def a():
                    return b()

                def b():
                    return a()

                def f():
                    m = a()
                    m.run()
                """)
        }
    )
    assert unresolved(g)[("app.py::f", "m.run")] == R.UNKNOWN_RECEIVER


def test_a_shadowing_parameter_blocks_the_factory():
    g = build(
        {
            "app.py": mod("""
                def make():
                    return Base()

                def f(make):
                    m = make()
                    m.run()
                """)
        }
    )
    assert calls_from(g, "app.py::f") == set()


def test_rebuilds_are_deterministic():
    files = {
        "app.py": mod("def make():\n    return Base()\ndef f():\n    make().run()\n")
    }
    assert build(files).edges == build(files).edges
