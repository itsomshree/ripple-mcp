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


BASE = """
    class Base:
        def predict(self): ...

    REG: dict[str, Base] = {}
    """


def test_subscript_lookup_resolves_the_element_method():
    g = build(
        {
            "app.py": BASE
            + """
    def f(k):
        m = REG[k]
        m.predict()
    """
        }
    )
    assert calls_from(g, "app.py::f") == {"app.py::Base.predict"}


def test_get_and_get_with_default_resolve():
    g = build(
        {
            "app.py": BASE
            + """
    def a(k):
        m = REG.get(k)
        m.predict()

    def b(k):
        m = REG.get(k, None)
        m.predict()
    """
        }
    )
    for fn in "ab":
        assert calls_from(g, f"app.py::{fn}") == {"app.py::Base.predict"}


def test_lookup_reaches_overrides_of_the_element_type():
    g = build(
        {
            "app.py": """
            class Base:
                def predict(self): ...

            class A(Base):
                def predict(self): ...

            class B(Base):
                def predict(self): ...

            class C(Base): ...

            REG: dict[str, Base] = {}

            def f(k):
                m = REG[k]
                m.predict()
            """
        }
    )
    assert calls_from(g, "app.py::f") == {
        "app.py::Base.predict",
        "app.py::A.predict",
        "app.py::B.predict",
    }


def test_registry_shape_imported_container_and_element_type():
    g = build(
        {
            "app/__init__.py": "",
            "app/ml/__init__.py": "",
            "app/ml/base.py": "class BaseMLModel:\n    def predict(self): ...\n",
            "app/ml/registry.py": (
                "from app.ml.base import BaseMLModel\n"
                "MODEL_REGISTRY: dict[str, BaseMLModel] = {}\n"
            ),
            "app/svc.py": """
                from app.ml.registry import MODEL_REGISTRY

                def run(name):
                    model = MODEL_REGISTRY[name]
                    return model.predict()

                def run_get(name):
                    model = MODEL_REGISTRY.get(name)
                    return model.predict()
                """,
        }
    )
    target = {"app/ml/base.py::BaseMLModel.predict"}
    assert calls_from(g, "app/svc.py::run") == target
    assert calls_from(g, "app/svc.py::run_get") == target


def test_module_qualified_and_aliased_container_forms():
    g = build(
        {
            "app/__init__.py": "",
            "app/reg.py": BASE,
            "a.py": "import app.reg\ndef f(k):\n    m = app.reg.REG[k]\n    m.predict()\n",
            "b.py": "from app import reg\ndef f(k):\n    m = reg.REG[k]\n    m.predict()\n",
            "c.py": "import app.reg as r\ndef f(k):\n    m = r.REG.get(k)\n    m.predict()\n",
            "d.py": "from app.reg import REG as R\ndef f(k):\n    m = R[k]\n    m.predict()\n",
        }
    )
    for x in "abcd":
        assert calls_from(g, f"{x}.py::f") == {"app/reg.py::Base.predict"}


def test_container_reexported_through_a_package_init():
    g = build(
        {
            "pkg/__init__.py": "from .reg import REG\n",
            "pkg/reg.py": BASE,
            "x.py": "from pkg import REG\ndef f(k):\n    m = REG[k]\n    m.predict()\n",
        }
    )
    assert calls_from(g, "x.py::f") == {"pkg/reg.py::Base.predict"}


def test_optional_element_and_function_local_container():
    g = build(
        {
            "app.py": """
            class Base:
                def predict(self): ...

            OPT: dict[str, Base | None] = {}

            def a(k):
                m = OPT[k]
                m.predict()

            def b():
                local: list[Base] = []
                m = local[0]
                m.predict()
            """
        }
    )
    for fn in "ab":
        assert calls_from(g, f"app.py::{fn}") == {"app.py::Base.predict"}


def test_a_parameter_shadows_the_container():
    g = build(
        {
            "app.py": BASE
            + """
    def f(REG, k):
        m = REG[k]
        m.predict()
    """
        }
    )
    assert calls_from(g, "app.py::f") == set()
    assert unresolved(g)[("app.py::f", "m.predict")] == R.UNKNOWN_RECEIVER


def test_unannotated_and_union_containers_stay_unresolved():
    g = build(
        {
            "app.py": """
            class A:
                def predict(self): ...

            class B:
                def predict(self): ...

            PLAIN = {}
            UNION: dict[str, A | B] = {}

            def f(k):
                m = PLAIN[k]
                m.predict()

            def g(k):
                m = UNION[k]
                m.predict()
            """
        }
    )
    assert calls_from(g, "app.py::f") == set()
    assert calls_from(g, "app.py::g") == set()
    u = unresolved(g)
    assert u[("app.py::f", "m.predict")] == R.UNKNOWN_RECEIVER
    assert u[("app.py::g", "m.predict")] == R.UNKNOWN_RECEIVER


def test_external_element_type_is_reported_external():
    g = build(
        {
            "app.py": """
            from fastapi.security import HTTPBearer

            REG: dict[str, HTTPBearer] = {}

            def f(k):
                m = REG[k]
                m.verify()
            """
        }
    )
    assert unresolved(g)[("app.py::f", "m.verify")] == R.EXTERNAL


def test_get_on_a_non_container_behaves_as_before():
    g = build(
        {
            "app.py": """
            import requests

            def f(url):
                r = requests.get(url)
                r.json()
            """
        }
    )
    assert unresolved(g)[("app.py::f", "r.json")] == R.EXTERNAL


def test_rebuilds_are_deterministic():
    files = {"app.py": BASE + "def f(k):\n    m = REG[k]\n    m.predict()\n"}
    assert build(files).edges == build(files).edges
