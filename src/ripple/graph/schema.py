from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field


class NodeType(StrEnum):
    FILE = "File"
    FUNCTION = "Function"
    CLASS = "Class"
    API_ENDPOINT = "APIEndpoint"
    DB_TABLE = "DBTable"
    TEST = "Test"


class EdgeType(StrEnum):
    CALLS = "CALLS"
    DEFINED_IN = "DEFINED_IN"
    HANDLES = "HANDLES"
    QUERIES = "QUERIES"
    TESTS = "TESTS"
    IMPORTS = "IMPORTS"
    DEPENDS_ON = "DEPENDS_ON"
    MAPS_TO = "MAPS_TO"
    INHERITS = "INHERITS"


def file_id(path: str) -> str:
    return path


def symbol_id(path: str, qualname: str) -> str:
    return f"{path}::{qualname}"


def endpoint_id(method: str, route: str) -> str:
    return f"endpoint::{method.upper()} {route}"


def table_id(name: str) -> str:
    return f"table: {name.lower()}"


class _Node(BaseModel):
    id: str
    name: str

    def to_properties(self) -> dict:
        return self.model_dump(mode="json", exclude_none=True, exclude={"type"})


class SymbolNode(_Node):
    qualname: str
    file_path: str
    line_start: int
    line_end: int


class FileNode(_Node):
    type: Literal[NodeType.FILE] = NodeType.FILE
    path: str
    content_hash: str
    is_test: bool = False


class FunctionNode(SymbolNode):
    type: Literal[NodeType.FUNCTION] = NodeType.FUNCTION
    is_async: bool = False
    class_name: str | None = None
    decorators: list[str] = Field(default_factory=list)


class ClassNode(SymbolNode):
    type: Literal[NodeType.CLASS] = NodeType.CLASS
    bases: list[str] = Field(default_factory=list)


class APIEndpointNode(_Node):
    type: Literal[NodeType.API_ENDPOINT] = NodeType.API_ENDPOINT
    method: str
    route: str
    exact: bool = True
    mounted: bool = True


class DBTableNode(_Node):
    type: Literal[NodeType.DB_TABLE] = NodeType.DB_TABLE


class TestNode(SymbolNode):
    __test__ = False

    type: Literal[NodeType.TEST] = NodeType.TEST
    is_async: bool = False
    class_name: str | None = None


Node = Annotated[
    FileNode | FunctionNode | ClassNode | APIEndpointNode | DBTableNode | TestNode,
    Field(discriminator="type"),
]


class Edge(BaseModel):
    model_config = ConfigDict(frozen=True)

    type: EdgeType
    src: str
    dst: str
    access: AccessMode | None = None
    via: Evidence | None = None


class AccessMode(StrEnum):
    READ = "read"
    WRITE = "write"


class Evidence(StrEnum):
    CALL = "call"
    HTTP = "http"
    NAME = "name"


class TableAccess(BaseModel):
    model_config = ConfigDict(frozen=True)

    table: str
    access: AccessMode


class TableUse(BaseModel):
    model_config = ConfigDict(frozen=True)

    owner_id: str
    table: str
    access: AccessMode
    line: int
    source: Literal["sql", "orm"] = "sql"


class ModelRef(BaseModel):
    model_config = ConfigDict(frozen=True)

    owner_id: str
    ref: str
    access: AccessMode
    line: int
    called: bool = False


class HttpCallRef(BaseModel):
    model_config = ConfigDict(frozen=True)

    owner_id: str
    method: str
    path: str
    line: int


class CoverageFacts(BaseModel):
    path: str
    http: list[HttpCallRef] = Field(default_factory=list)


class SqlExtraction(BaseModel):
    accesses: list[TableAccess] = Field(default_factory=list)
    error: str | None = None


class CallRef(BaseModel):
    caller_id: str
    target: str
    line: int


class RouteRef(BaseModel):
    handler_id: str
    receiver: str
    method: str
    path: str
    line: int


class UnresolvedReason(StrEnum):
    EXTERNAL = "external"
    BUILTIN = "builtin"
    UNKNOWN_RECEIVER = "unknown_receiver"
    AMBIGUOUS = "ambiguous"
    NOT_FOUND = "not_found"


class UnresolvedCall(BaseModel):
    caller_id: str
    target: str
    line: int
    reason: UnresolvedReason
    kind: Literal["call", "depends"] = "call"


class ImportRef(BaseModel):
    module: str
    names: list[tuple[str, str | None]] = Field(default_factory=list)
    alias: str | None = None
    level: int = 0
    line: int


class InstanceRef(BaseModel):
    scope_id: str
    var: str
    ctor: str
    line: int
    via: Literal["call", "item"] = "call"


class ParamRef(BaseModel):
    scope_id: str
    var: str
    expr: str
    line: int


class ContainerRef(BaseModel):
    scope_id: str
    var: str
    elem: str
    line: int


class ParsedFile(BaseModel):
    path: str
    nodes: list[Node] = Field(default_factory=list)
    edges: list[Edge] = Field(default_factory=list)
    calls: list[CallRef] = Field(default_factory=list)
    imports: list[ImportRef] = Field(default_factory=list)
    instances: list[InstanceRef] = Field(default_factory=list)
    bound: dict[str, list[str]] = Field(default_factory=dict)
    containers: list[ContainerRef] = Field(default_factory=list)
    returns: list[ReturnRef] = Field(default_factory=list)
    params: list[ParamRef] = Field(default_factory=list)
    error: str | None = None


class RouterKind(StrEnum):
    APP = "app"
    ROUTER = "router"


class RouterDecl(BaseModel):
    file_path: str
    var: str
    ctor: str
    kind: RouterKind
    prefix: str | None
    line: int


class MountRef(BaseModel):
    file_path: str
    parent: str
    child: str
    prefix: str | None
    line: int


class DependRef(BaseModel):
    owner_id: str
    ctor: str
    target: str
    line: int


class ReturnRef(BaseModel):
    owner_id: str
    kind: Literal["annotation", "name", "call", "item", "other"]
    expr: str = ""
    line: int


class FastAPIFacts(BaseModel):
    path: str
    routes: list[RouteRef] = Field(default_factory=list)
    routers: list[RouterDecl] = Field(default_factory=list)
    mounts: list[MountRef] = Field(default_factory=list)
    depends: list[DependRef] = Field(default_factory=list)


class ModelDecl(BaseModel):
    class_id: str
    file_path: str
    line: int
    table: str | None = None
    abstract: bool = False
    non_literal: bool = False


class DbIssueReason(StrEnum):
    NON_LITERAL_TABLENAME = "non_literal_tablename"
    NON_LITERAL_SQL = "non_literal_sql"
    UNPARSEABLE_SQL = "unparseable_sql"


class DbIssue(BaseModel):
    file_path: str
    line: int
    subject: str
    reason: DbIssueReason


class DBFacts(BaseModel):
    path: str
    models: list[ModelDecl] = Field(default_factory=list)
    uses: list[TableUse] = Field(default_factory=list)
    refs: list[ModelRef] = Field(default_factory=list)
    issues: list[DbIssue] = Field(default_factory=list)


class ResolvedModel(BaseModel):
    class_id: str
    file_path: str
    table: str
    own: bool


class ModelResolution(BaseModel):
    models: list[ResolvedModel] = Field(default_factory=list)
    issues: list[DbIssue] = Field(default_factory=list)


class UsageResolution(BaseModel):
    uses: list[TableUse] = Field(default_factory=list)


class RouteIssueReason(StrEnum):
    UNKNOWN_RECEIVER = "unknown_receiver"
    UNRESOLVED_MOUNT = "unresolved_mount"
    NON_LITERAL_PREFIX = "non_literal_prefix"
    MOUNT_CYCLE = "mount_cycle"


class RouteIssue(BaseModel):
    file_path: str
    line: int
    subject: str
    reason: RouteIssueReason


class ResolvedRoute(BaseModel):
    handler_id: str
    method: str
    path: str
    declared_path: str
    line: int
    exact: bool
    mounted: bool


class RouteResolution(BaseModel):
    routes: list[ResolvedRoute] = Field(default_factory=list)
    issues: list[RouteIssue] = Field(default_factory=list)
