from __future__ import annotations

import ast
import hashlib
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Literal

from ripple.graph.schema import (
    CallRef,
    ClassNode,
    ContainerRef,
    Edge,
    EdgeType,
    FileNode,
    FunctionNode,
    ImportRef,
    InstanceRef,
    Node,
    ParamRef,
    ParsedFile,
    ReturnRef,
    file_id,
    symbol_id,
)
from ripple.parsers.scopes import Bindings, collect_bindings, own_nodes, parameter_names


def parse_python_file(abs_path: Path, rel_path: str) -> ParsedFile:
    raw = abs_path.read_bytes()
    return parse_python_source(
        raw.decode("utf-8", errors="replace"),
        rel_path,
        content_hash=hashlib.sha256(raw).hexdigest(),
    )


def parse_python_source(
    source: str, path: str, content_hash: str | None = None
) -> ParsedFile:
    path = PurePosixPath(path.replace("\\", "/")).as_posix()
    content_hash = content_hash or hashlib.sha256(source.encode("utf-8")).hexdigest()

    file_node = FileNode(
        id=file_id(path),
        name=PurePosixPath(path).name,
        path=path,
        content_hash=content_hash,
        is_test=_is_test_path(path),
    )

    try:
        tree = ast.parse(source, filename=path)
    except (SyntaxError, ValueError, RecursionError) as exc:
        return ParsedFile(
            path=path, nodes=[file_node], error=f"{type(exc).__name__}: {exc}"
        )

    collector = _Collector(path)
    collector.visit(tree)
    collector.record_module(tree)

    return ParsedFile(
        path=path,
        nodes=[file_node, *collector.nodes],
        edges=collector.edges,
        calls=collector.calls,
        imports=collector.imports,
        instances=collector.instances,
        bound=collector.bound,
        containers=collector.containers,
        returns=collector.returns,
        params=collector.params,
    )


def _is_test_path(path: str) -> bool:
    p = PurePosixPath(path)
    return (
        p.name.startswith("test_")
        or p.name.endswith("_test.py")
        or p.name == "conftest.py"
        or "tests" in p.parts[:-1]
    )


def _dotted_name(expr: ast.expr) -> str | None:
    parts: list[str] = []
    while isinstance(expr, ast.Attribute):
        parts.append(expr.attr)
        expr = expr.value
    if isinstance(expr, ast.Name):
        parts.append(expr.id)
        return ".".join(reversed(parts))
    return None


def _call_target(value: ast.expr) -> str | None:
    return _dotted_name(value.func) if isinstance(value, ast.Call) else None


_MAPPINGS = frozenset(
    {"dict", "Dict", "Mapping", "MutableMapping", "defaultdict", "OrderDict"}
)
_SEQUENCES = frozenset(
    {"list", "List", "Sequence", "MutableSequence", "set", "Set", "frozenset"}
)
_TUPLES = frozenset({"tuple", "Tuple"})


def _is_none(expr: ast.expr) -> bool:
    return isinstance(expr, ast.Constant) and expr.value is None


def _unwrap_optional(expr: ast.expr) -> ast.expr:
    if isinstance(expr, ast.BinOp) and isinstance(expr.op, ast.BitOr):
        rest = [s for s in (expr.left, expr.right) if not _is_none(s)]
        return _unwrap_optional(rest[0]) if len(rest) == 1 else expr
    if isinstance(expr, ast.Subscript):
        head = _dotted_name(expr.value)
        if head is not None and head.rpartition(".")[2] == "Optional":
            return _unwrap_optional(expr.slice)
    return expr


def _element_type(annotation: ast.expr) -> str | None:
    ann = _unwrap_optional(annotation)
    if not isinstance(ann, ast.Subscript):
        return None
    head = _dotted_name(ann.value)
    if head is None:
        return None
    tail = head.rpartition(".")[2]
    items = list(ann.slice.elts) if isinstance(ann.slice, ast.Tuple) else [ann.slice]
    is_sequence = tail in _SEQUENCES and len(items) == 1
    is_tuple = (
        tail in _TUPLES
        and len(items) == 2
        and isinstance(items[1], ast.Constant)
        and items[1].value is Ellipsis
    )
    if tail in _MAPPINGS and len(items) == 2:
        elem = items[1]
    elif is_sequence or is_tuple:
        elem = items[0]
    else:
        return None
    return _dotted_name(_unwrap_optional(elem))


_SELF_NAMES = frozenset({"self", "cls"})


def _forward(expr: ast.expr) -> ast.expr:
    if isinstance(expr, ast.Constant) and isinstance(expr.value, str):
        try:
            return ast.parse(expr.value, mode="eval").body
        except (SyntaxError, ValueError, RecursionError):
            return expr
    return expr


def _annotation_name(annotation: ast.expr) -> str | None:
    ann = _forward(_unwrap_optional(_forward(annotation)))
    return _dotted_name(ann)


def _return_ref(owner_id: str, node: ast.Return) -> ReturnRef | None:
    value = node.value
    if value is None or (isinstance(value, ast.Constant) and value.value is None):
        return None
    kind, expr = "other", ""
    if isinstance(value, ast.Name):
        kind, expr = "name", value.id
    elif isinstance(value, ast.Call):
        target = _dotted_name(value.func)
        if target is not None:
            kind, expr = "call", target
    elif isinstance(value, ast.Subscript) and not isinstance(value.slice, ast.Slice):
        container = _dotted_name(value.value)
        if container is not None:
            kind, expr = "item", container
    return ReturnRef(owner_id=owner_id, kind=kind, expr=expr, line=value.lineno)


def _return_facts(owner_id: str, node: ast.FunctionDef) -> list[ReturnRef]:
    if node.returns is not None:
        name = _dotted_name(_unwrap_optional(node.returns))
        return [
            ReturnRef(
                owner_id=owner_id,
                kind="annotation" if name else "other",
                expr=name or "",
                line=node.returns.lineno,
            )
        ]

    exits = sorted(
        (
            n
            for n in own_nodes(node.body)
            if isinstance(n, (ast.Return, ast.Yield, ast.YieldFrom))
        ),
        key=lambda n: (n.lineno, n.col_offset),
    )
    found: dict[tuple[str, str], ReturnRef] = {}
    for n in exits:
        if not isinstance(n, ast.Return):
            return [ReturnRef(owner_id=owner_id, kind="other", line=n.lineno)]
        ref = _return_ref(owner_id, n)
        if ref is not None:
            found.setdefault((ref.kind, ref.expr), ref)
    return list(found.values())


@dataclass(frozen=True)
class _Scope:
    kind: Literal["class", "function"]
    qualname: str
    id: str


class _Collector(ast.NodeVisitor):
    def __init__(self, path: str) -> None:
        self.path = path
        self.file_id = file_id(path)
        self.nodes: list[Node] = []
        self.edges: list[Edge] = []
        self.calls: list[CallRef] = []
        self.imports: list[ImportRef] = []
        self.instances: list[InstanceRef] = []
        self.bound: dict[str, list[str]] = {}
        self.containers: list[ContainerRef] = []
        self.returns: list[ReturnRef] = []
        self.params: list[ParamRef] = []
        self._scope: list[_Scope] = []
        self._seen: set[str] = set()

    def _qualname(self, name: str) -> str:
        return f"{self._scope[-1].qualname}.{name}" if self._scope else name

    def _current_caller(self) -> str:
        for scope in reversed(self._scope):
            if scope.kind == "function":
                return scope.id
        return self.file_id

    def _register(self, sid: str) -> bool:
        if sid in self._seen:
            return False
        self._seen.add(sid)
        return True

    def _defined_in(self, sid: str) -> None:
        self.edges.append(Edge(type=EdgeType.DEFINED_IN, src=sid, dst=self.file_id))

    def _bind_scope(
        self,
        scope_id: str,
        body: Iterable[ast.stmt],
        params: Iterable[str] = (),
        extra: Iterable[str] = (),
        keep_names: bool = True,
    ) -> Bindings:
        found = collect_bindings(body, params, extra)
        if keep_names and found.names:
            self.bound[scope_id] = sorted(found.names)
        for var in sorted(found.single):
            assignment = found.single[var]
            value = assignment.value
            ctor = _call_target(value)
            if ctor is not None:
                self.instances.append(
                    InstanceRef(
                        scope_id=scope_id, var=var, ctor=ctor, line=assignment.line
                    )
                )
            elif isinstance(value, ast.Subscript) and not isinstance(
                value.slice, ast.Slice
            ):
                container = _dotted_name(value.value)
                if container is not None:
                    self.instances.append(
                        InstanceRef(
                            scope_id=scope_id,
                            var=var,
                            ctor=container,
                            line=assignment.line,
                            via="item",
                        )
                    )
            if assignment.annotation is not None:
                elem = _element_type(assignment.annotation)
                if elem is not None:
                    self.containers.append(
                        ContainerRef(
                            scope_id=scope_id,
                            var=var,
                            elem=elem,
                            line=assignment.line,
                        )
                    )
        return found

    def _record_params(
        self, scope_id: str, args: ast.arguments, unique: frozenset[str]
    ) -> None:
        for a in (*args.posonlyargs, *args.args, *args.kwonlyargs):
            if a.annotation is None or a.arg in _SELF_NAMES or a.arg not in unique:
                continue
            name = _annotation_name(a.annotation)
            if name is not None:
                self.params.append(
                    ParamRef(scope_id=scope_id, var=a.arg, expr=name, line=a.lineno)
                )

    def record_module(self, tree: ast.Module) -> None:
        rebound = [
            name
            for node in ast.walk(tree)
            if isinstance(node, ast.Global)
            for name in node.names
        ]
        self._bind_scope(self.file_id, tree.body, extra=rebound, keep_names=False)

    @staticmethod
    def _span_start(
        node: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef,
    ) -> int:
        return min([node.lineno, *(d.lineno for d in node.decorator_list)])

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        for dec in node.decorator_list:
            self.visit(dec)
        for base in node.bases:
            self.visit(base)
        for kw in node.keywords:
            self.visit(kw.value)

        qualname = self._qualname(node.name)
        sid = symbol_id(self.path, qualname)
        if self._register(sid):
            self.nodes.append(
                ClassNode(
                    id=sid,
                    name=node.name,
                    qualname=qualname,
                    file_path=self.path,
                    line_start=self._span_start(node),
                    line_end=node.end_lineno or node.lineno,
                    bases=[ast.unparse(b) for b in node.bases],
                )
            )
            self._defined_in(sid)

        self._scope.append(_Scope("class", qualname, sid))
        for stmt in node.body:
            self.visit(stmt)
        self._scope.pop()

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._visit_function(node, is_async=False)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._visit_function(node, is_async=True)

    def _visit_function(
        self, node: ast.FunctionDef | ast.AsyncFunctionDef, is_async: bool
    ) -> None:
        for dec in node.decorator_list:
            self.visit(dec)
        for default in node.args.defaults:
            self.visit(default)
        for default in node.args.kw_defaults:
            if default is not None:
                self.visit(default)

        enclosing = self._scope[-1] if self._scope else None
        qualname = self._qualname(node.name)
        sid = symbol_id(self.path, qualname)

        if self._register(sid):
            self.nodes.append(
                FunctionNode(
                    id=sid,
                    name=node.name,
                    qualname=qualname,
                    file_path=self.path,
                    line_start=self._span_start(node),
                    line_end=node.end_lineno or node.lineno,
                    is_async=is_async,
                    class_name=(
                        enclosing.qualname
                        if enclosing and enclosing.kind == "class"
                        else None
                    ),
                    decorators=[ast.unparse(d) for d in node.decorator_list],
                )
            )
            self._defined_in(sid)
            bindings = self._bind_scope(sid, node.body, parameter_names(node.args))
            self._record_params(sid, node.args, bindings.unique)
            if not is_async:
                self.returns.extend(_return_facts(sid, node))
        self._scope.append(_Scope("function", qualname, sid))
        for stmt in node.body:
            self.visit(stmt)
        self._scope.pop()

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            self.imports.append(
                ImportRef(
                    module=alias.name,
                    alias=alias.asname,
                    line=node.lineno,
                )
            )

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        if node.level == 0 and node.module == "__future__":
            return
        self.imports.append(
            ImportRef(
                module=node.module or "",
                names=[(a.name, a.asname) for a in node.names],
                level=node.level,
                line=node.lineno,
            )
        )

    def visit_Call(self, node: ast.Call) -> None:
        target = _dotted_name(node.func)
        if target is not None:
            self.calls.append(
                CallRef(
                    caller_id=self._current_caller(), target=target, line=node.lineno
                )
            )
        self.generic_visit(node)
