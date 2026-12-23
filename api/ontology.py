"""Ontology Editor API — hard-depends on the knowledge-graph plugin.

Spec: intellect-team/specs/ontology-editor/spec.md

Routes under /api/ontology/*:
  GET  /health                          KG 插件可用性健康检查（4 层检测）
  GET  /scopes                          列出当前用户可见的 scope
  GET  /namespaces?scope=               列出当前 scope 可访问的命名图及统计
  GET  /classes?scope=&namespace=&topic=    获取类层次
  POST /classes                         新增/更新类（skills-kg 返回 403）
  DELETE /classes/<uri>                 删除类（skills-kg 返回 403）
  GET  /properties?scope=&namespace=&topic= 获取属性列表
  POST /properties                      新增/更新属性（skills-kg 返回 403）
  DELETE /properties/<uri>              删除属性（skills-kg 返回 403）
  GET  /individuals?scope=&namespace=&topic= 获取实例列表
  POST /individuals                     新增/更新实例（skills-kg 返回 403）
  DELETE /individuals/<uri>             删除实例（skills-kg 返回 403）
  POST /sparql                          执行 SPARQL SELECT/CONSTRUCT/ASK
  POST /sparql/update                   执行 SPARQL UPDATE（skills-kg 返回 403）
  POST /import                          导入 OWL/Turtle 文件到指定命名图
  GET  /export?scope=&namespace=&topic=&format=  导出命名图为 OWL/Turtle
  GET  /queries?scope=                  列出已保存的 SPARQL 查询
  POST /queries                         保存 SPARQL 查询
  DELETE /queries/<id>                  删除已保存的查询

当 KG 插件未安装/禁用/损坏/后端不可达时，除 /health 外的所有路由
返回 503 + {"error": "...", "status": "..."}，前端据此渲染降级视图。
"""

from __future__ import annotations

import importlib.util
import json
import logging
import os
import re
import sys
import threading
import time
import types
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, unquote, urlsplit

from api.helpers import bad, j, read_body

logger = logging.getLogger(__name__)

# 用于 _list_scopes(handler) 调用 resolve_member_id 时构造的最小 parsed 对象
_EMPTY_PARSED = urlsplit("/")

# ── KG 插件路径定位 ──────────────────────────────────────────────────────────

# 项目根: intellect-webui/api/ontology.py → intellect-webui/ → intellect-ontoweb/
_PROJECT_ROOT = Path(__file__).resolve().parents[2]
_KG_PLUGIN_DIR = _PROJECT_ROOT / "intellect-team" / "plugins" / "knowledge-graph"

# 缓存已加载的 KG 插件模块，避免每次请求重复 import
_KG_MODULES_LOCK = threading.RLock()
_KG_MODULES_CACHE: Optional[Dict[str, Any]] = None
_KG_STORE_CACHE: Any = None


def _kg_plugin_dir() -> Path:
    """返回 KG 插件目录路径。优先 intellect-team/plugins/，回退 ~/.intellect/plugins/。"""
    if _KG_PLUGIN_DIR.is_dir():
        return _KG_PLUGIN_DIR
    # 用户安装的插件目录
    home = os.environ.get("INTELLECT_HOME", str(Path.home() / ".intellect"))
    user_dir = Path(home) / "plugins" / "knowledge-graph"
    if user_dir.is_dir():
        return user_dir
    return _KG_PLUGIN_DIR  # 返回默认路径（不存在），让上层报 plugin_missing


_KG_PKG_NAME = "intellect_plugins.knowledge_graph"
_KG_NS_PARENT = "intellect_plugins"


def _load_kg_modules() -> Dict[str, Any]:
    """加载 KG 插件作为完整的命名空间包，使相对导入（``from ..store_abc``）可用。

    与 ``intellect_cli.plugins.PluginManager._load_directory_module`` 同款做法：
    先确保父命名空间包 ``intellect_plugins`` 存在，再把 KG 插件目录注册为
    ``intellect_plugins.knowledge_graph`` 子包，设置 ``__package__`` 与 ``__path__``
    让 ``stores/__init__.py`` 中的 ``from ..store_abc import KGStore`` 能解析到
    ``intellect_plugins.knowledge_graph.store_abc``。带缓存。
    """
    global _KG_MODULES_CACHE
    with _KG_MODULES_LOCK:
        if _KG_MODULES_CACHE is not None:
            return _KG_MODULES_CACHE
        plugin_dir = _kg_plugin_dir()
        init_file = plugin_dir / "__init__.py"
        if not init_file.exists():
            raise ImportError(f"No __init__.py in {plugin_dir}")
        # 确保父命名空间包存在
        if _KG_NS_PARENT not in sys.modules:
            ns_pkg = types.ModuleType(_KG_NS_PARENT)
            ns_pkg.__path__ = []  # type: ignore[attr-defined]
            ns_pkg.__package__ = _KG_NS_PARENT
            sys.modules[_KG_NS_PARENT] = ns_pkg
        # 若已加载过，先清掉旧的（避免热重载残留）
        if _KG_PKG_NAME in sys.modules:
            del sys.modules[_KG_PKG_NAME]
        spec = importlib.util.spec_from_file_location(
            _KG_PKG_NAME,
            str(init_file),
            submodule_search_locations=[str(plugin_dir)],
        )
        if spec is None or spec.loader is None:
            raise ImportError(f"Cannot create module spec for {init_file}")
        module = importlib.util.module_from_spec(spec)
        module.__package__ = _KG_PKG_NAME
        module.__path__ = [str(plugin_dir)]  # type: ignore[attr-defined]
        sys.modules[_KG_PKG_NAME] = module
        spec.loader.exec_module(module)
        # 通过属性访问拿子模块（exec_module 会触发 __init__.py 中的 from . import ...）
        modules: Dict[str, Any] = {
            "config": _import_kg_submodule("config"),
            "scope": _import_kg_submodule("scope"),
            "stores": _import_kg_submodule("stores"),
        }
        _KG_MODULES_CACHE = modules
        return modules


def _import_kg_submodule(name: str):
    """导入 KG 插件的子模块 ``intellect_plugins.knowledge_graph.<name>``。"""
    full = f"{_KG_PKG_NAME}.{name}"
    if full in sys.modules:
        return sys.modules[full]
    return importlib.import_module(full)


def _invalidate_kg_cache() -> None:
    """KG 插件状态变更时清除缓存，下次请求重新加载。"""
    global _KG_MODULES_CACHE
    with _KG_MODULES_LOCK:
        _KG_MODULES_CACHE = None


# ── 插件状态检测 ──────────────────────────────────────────────────────────────

def _is_plugin_enabled() -> bool:
    """检查 KG 插件是否在 config.yaml 的 enabled 列表中且不在 disabled 列表中。

    异常时 fail-open（返回 True）：config 加载失败不应阻断已安装的插件。
    Layer 2 的 import 检测会捕获真正的损坏。
    """
    import time
    t0 = time.time()
    try:
        from intellect_cli.plugins_cmd import _get_enabled_set, _get_disabled_set
        enabled = _get_enabled_set()
        disabled = _get_disabled_set()
        # 如果 enabled 列表为空（config 未配置），视为已启用（不阻断）
        if not enabled:
            return "knowledge-graph" not in disabled
        return "knowledge-graph" in enabled and "knowledge-graph" not in disabled
    except Exception as exc:
        logger.debug("Cannot check KG plugin enabled state (fail-open): %s", exc)
        return True
    finally:
        logger.info("_is_plugin_enabled took %.2f ms", (time.time() - t0) * 1000)


def _check_plugin_exists() -> bool:
    """Layer 1: 检查 KG 插件目录存在且无 .disabled 标记。"""
    import time
    t0 = time.time()
    try:
        plugin_dir = _kg_plugin_dir()
        if not plugin_dir.is_dir():
            return False
        if (plugin_dir / ".disabled").exists():
            return False
        return True
    finally:
        logger.info("_check_plugin_exists took %.2f ms", (time.time() - t0) * 1000)


def _check_plugin_importable() -> Tuple[bool, str]:
    """Layer 2: 检查 KG 插件核心模块能否 import。返回 (ok, error_detail)。"""
    import time
    t0 = time.time()
    try:
        _load_kg_modules()
        return True, ""
    except Exception as exc:
        return False, str(exc)
    finally:
        logger.info("_check_plugin_importable took %.2f ms", (time.time() - t0) * 1000)


_health_cache_status = None
_health_cache_result = None
_health_cache_timestamp = 0

def _health_check(handler=None) -> Dict[str, Any]:
    """健康检查：仅校验 KG 插件存在且可导入。

    设计原则：图数据库的连接、配置、命名图访问等运行时状态由 KG 插件自身
    管理（详见 intellect_cli/plugins_cmd.py 与 knowledge-graph/stores/），
    Ontology 面板不应重复校验这些底层细节——若插件存在且可导入，即视为
    可用；具体 API 调用失败时由各自的 try/except 返回错误信息。
    """
    import time
    global _health_cache_status, _health_cache_result, _health_cache_timestamp
    now = time.time()
    if _health_cache_status and now - _health_cache_timestamp < 60:
        logger.info("_health_check using cache, age=%.2fs", now - _health_cache_timestamp)
        return _health_cache_result
    logger.info("_health_check cache miss, recalculating...")
    
    # Layer 1: 插件存在性
    if not _check_plugin_exists():
        result = {"status": "plugin_missing"}
        _health_cache_status = "plugin_missing"
        _health_cache_result = result
        _health_cache_timestamp = now
        return result
    # 检查插件是否已启用（enabled 列表）
    if not _is_plugin_enabled():
        result = {"status": "plugin_disabled"}
        _health_cache_status = "plugin_disabled"
        _health_cache_result = result
        _health_cache_timestamp = now
        return result
    # Layer 2: 插件模块可导入性
    ok, detail = _check_plugin_importable()
    if not ok:
        result = {"status": "plugin_broken", "detail": detail}
        _health_cache_status = "plugin_broken"
        _health_cache_result = result
        _health_cache_timestamp = now
        return result
    # 全部通过：图数据库与命名图的可访问性交给 KG 插件与各 API 路由的运行时检查
    result = {"status": "ok", "scopes": _list_scopes(handler)}
    _health_cache_status = "ok"
    _health_cache_result = result
    _health_cache_timestamp = now
    return result


def _require_kg_ready(handler):
    """供非 /health 路由调用：KG 插件不可用时返回 503 响应。返回 None 表示可用。"""
    health = _health_check()
    if health["status"] != "ok":
        j(handler, {
            "error": f"KG plugin not ready: {health['status']}",
            "status": health["status"],
            "detail": health.get("detail", ""),
        }, status=503)
        return health
    return None


# ── Scope 与命名图 ───────────────────────────────────────────────────────────

def _list_scopes(handler=None) -> Dict[str, Any]:
    """列出当前用户可见的 scope。MVP: 返回 global + personal（如有 member 上下文）。

    优先通过 resolve_member_id(handler, parsed) 从请求上下文解析 member ID；
    若失败（旧逻辑兼容），回退到环境变量 INTELLECT_MEMBER_ID。
    开发/测试环境无 member_id 时，提供默认 personal/test 供用户创建数据。
    """
    scopes: Dict[str, Any] = {"global": True}
    member_id = None
    if handler is not None:
        try:
            from api.members import resolve_member_id, agent_membership_available
            if agent_membership_available():
                member_id = resolve_member_id(handler, _EMPTY_PARSED)
        except Exception as exc:
            logger.debug("resolve_member_id failed: %s", exc)
    if not member_id:
        member_id = os.environ.get("INTELLECT_MEMBER_ID") or os.environ.get("INTELLECT_MEMBER")
    if member_id:
        scopes[f"personal/{member_id}"] = True
    else:
        scopes["personal/test"] = True
    return scopes


def _resolve_scope_from_request(handler, parsed) -> str:
    """[DEPRECATED v2] 旧接口：仅读 query 参数。保留向后兼容。

    v2 重写为 resolve_scope_ontology(handler, parsed)，对齐 KG 插件优先级链。
    """
    qs = parse_qs(parsed.query or "")
    scope = (qs.get("scope", [""])[0] or "").strip()
    if scope:
        return scope
    scopes = _list_scopes(handler)
    if "personal" in scopes:
        return scopes["personal"] if isinstance(scopes["personal"], str) else "personal"
    return "global"


def resolve_scope_ontology(handler, parsed=None) -> str:
    """v2: Ontology 模块专用 scope 解析，与 KG 插件 resolve_scope() 优先级链对齐。

    优先级：project > team > personal > global
    - 显式 ?scope= 参数仅管理员可覆盖
    - 普通用户的 ?scope= 必须是自身 scope，否则 fallback 到自动解析（避免越权）
    - 测试环境（无用户登录）允许使用显式 scope 参数

    见 tech-spec §3.2。
    """
    if parsed is None:
        parsed = _EMPTY_PARSED

    qs = parse_qs(parsed.query or "")
    explicit = (qs.get("scope", [""])[0] or "").strip()
    if explicit:
        try:
            from api.plugins_manage import _is_admin
            if _is_admin(handler):
                return explicit
        except Exception:
            logger.debug("admin check failed in resolve_scope_ontology", exc_info=True)
        own = _auto_resolve_scope(handler, parsed)
        if explicit == own:
            return own
        if own == "global":
            return explicit
        # 不一致则 fallback 到自动解析（不报错，避免泄漏信息）

    return _auto_resolve_scope(handler, parsed)


def _auto_resolve_scope(handler, parsed) -> str:
    """按 project > team > personal > global 优先级解析当前用户 scope。"""
    member_id = None
    team_id = None
    project_id = None
    try:
        from api.members import (
            resolve_member_id, resolve_team_id, resolve_project_id,
            agent_membership_available,
        )
        if agent_membership_available():
            member_id = resolve_member_id(handler, parsed)
            if member_id:
                team_id = resolve_team_id(handler, parsed, member_id=member_id)
                project_id = resolve_project_id(handler, parsed, member_id=member_id)
    except Exception as exc:
        logger.debug("membership resolve failed: %s", exc)

    if not member_id:
        member_id = os.environ.get("INTELLECT_MEMBER_ID") or os.environ.get("INTELLECT_MEMBER")

    if project_id:
        return f"project/{project_id}"
    if team_id:
        return f"team/{team_id}"
    if member_id:
        return f"personal/{member_id}"
    return "personal/test"


def _check_write_allowed(handler, scope: str, namespace: str) -> bool:
    """v2 写保护：返回 True 表示已发送 403 响应；False 表示允许写。

    规则（见 tech-spec §3.3）：
    - skills-kg 全局只读（前端用户）
    - global scope 下其他 namespace 全部拒绝（脏数据防再生）
    - personal/team/project scope：调用者只能写自身 scope，可写任意非只读 namespace
    """
    if namespace == "skills-kg":
        j(handler, {
            "error": "skills-kg is system-level read-only; writes are managed by skills_scanner",
        }, status=403)
        return True

    if scope == "global":
        j(handler, {
            "error": f"global scope is system-level; cannot write to {namespace} "
                     f"(use personal/team/project scope)",
        }, status=403)
        return True

    try:
        from api.plugins_manage import _is_admin
        if _is_admin(handler):
            return False
    except Exception:
        logger.debug("admin check failed in _check_write_allowed", exc_info=True)

    own_scope = _auto_resolve_scope(handler, _EMPTY_PARSED)
    if own_scope and own_scope != "global" and scope != own_scope:
        j(handler, {
            "error": f"scope mismatch: caller owns '{own_scope}' but tried to write '{scope}'",
        }, status=403)
        return True

    return False


def _get_store():
    """获取 KG store 实例（调用前需确认 KG 插件可用）。双重检查锁定，避免并发创建多个 store。"""
    global _KG_STORE_CACHE
    if _KG_STORE_CACHE is not None:
        return _KG_STORE_CACHE
    with _KG_MODULES_LOCK:
        if _KG_STORE_CACHE is not None:
            return _KG_STORE_CACHE
        mods = _load_kg_modules()
        cfg = mods["config"].load_config()
        store = mods["stores"].create_store(cfg)
        # GraphDB: 自动创建 repository（如果不存在）
        if hasattr(store, "ensure_repository"):
            store.ensure_repository()
        _KG_STORE_CACHE = store
        _initialize_skill_ontology(_KG_STORE_CACHE, mods)
        return _KG_STORE_CACHE


def _initialize_skill_ontology(store, mods):
    """初始化技能知识本体到 schema-kg 命名图。"""
    try:
        plugin_dir = _kg_plugin_dir()
        ontology_file = plugin_dir / "schemas" / "skill-ontology.ttl"
        if not ontology_file.exists():
            logger.info("Skill ontology file not found: %s", ontology_file)
            return

        schema_uri = mods["scope"].graph_uri("schema-kg", scope="global", sub_scope="skill-ontology")
        g = store._graph_for("schema-kg", "global", "skill-ontology")

        existing_triples = list(g)
        if existing_triples:
            logger.info("Skill ontology already loaded (%d triples), skipping", len(existing_triples))
            return

        g.parse(str(ontology_file), format="turtle")
        logger.info("Loaded skill ontology: %d triples into %s", len(g), schema_uri)
    except Exception as exc:
        logger.warning("Failed to initialize skill ontology: %s", exc)


def _get_graph_uri(namespace: str, scope: str, topic: Optional[str] = None) -> str:
    """获取命名图的 URI。

    Spec: schema-kg 和 document-kg 支持 sub_scope（topic）。
    skills-kg 虽在 SUB_SCOPE_NAMESPACES 中，但为只读系统图，不接受用户 topic。
    """
    mods = _load_kg_modules()
    scope_mod = mods["scope"]
    sub_scope = topic if namespace in ("schema-kg", "document-kg") else None
    return scope_mod.graph_uri(namespace, scope=scope, sub_scope=sub_scope)


# ── SPARQL 辅助 ──────────────────────────────────────────────────────────────

# skills-kg 是只读的，写操作返回 403
_READONLY_NAMESPACES = {"skills-kg"}

VALID_NAMESPACES = {"schema-kg", "business-kg", "document-kg", "skills-kg"}


def _validate_namespace(ns: str) -> Optional[str]:
    """验证 namespace 参数。返回错误消息或 None。"""
    if ns not in VALID_NAMESPACES:
        return f"invalid namespace '{ns}'; supported: {sorted(VALID_NAMESPACES)}"
    return None


def _check_readonly(handler, namespace: str) -> bool:
    """检查是否为只读 namespace。返回 True 表示已发送 403 响应。"""
    if namespace in _READONLY_NAMESPACES:
        j(handler, {
            "error": f"namespace '{namespace}' is read-only (system-level)",
        }, status=403)
        return True
    return False


def _clean_val(v):
    """Normalize a SPARQL result value: convert rdflib terms to strings,
    treat empty/whitespace-only/string-'None' as empty string."""
    if v is None:
        return ""
    val_str = str(v).strip()
    if val_str.lower() == "none":
        return ""
    return val_str


def _sparql_escape(s: str) -> str:
    """转义 SPARQL 字符串字面量中的特殊字符。"""
    return s.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\r", "\\r")


# URI 合法性校验：防止 SPARQL 注入（<...> 上下文中的 URI 不能含 >、<、空白）
_URI_DANGEROUS = re.compile(r'[<>\s"{}|^`\\]')


def _validate_uri(uri: str) -> Optional[str]:
    """校验 URI 是否可安全地嵌入 SPARQL <...> 上下文。返回错误消息或 None。"""
    if not uri:
        return None  # 空值由调用方按 required 校验
    if _URI_DANGEROUS.search(uri):
        return f"URI contains illegal characters (forbidden: < > whitespace \" {{ }} | ^ ` \\): {uri[:80]}"
    return None


def _validate_uri_or_bad(handler, uri: str, field_name: str = "uri") -> Optional[bool]:
    """校验 URI，若非法则发送 400 响应并返回 True（表示已处理）。返回 None 表示合法。"""
    err = _validate_uri(uri)
    if err:
        bad(handler, f"invalid {field_name}: {err}", 400)
        return True
    return None


# qid 白名单：防止路径遍历
_QID_RE = re.compile(r'^[a-zA-Z0-9_-]{1,64}$')


def _validate_qid(qid: str) -> Optional[str]:
    """校验查询 ID 是否仅含安全字符。返回错误消息或 None。"""
    if not _QID_RE.match(qid):
        return f"invalid query id (allowed: a-z A-Z 0-9 _ - , max 64 chars): {qid[:40]}"
    return None


def _sparql_update(store, update_query: str) -> None:
    """执行 SPARQL UPDATE。通过 rdflib store 的 update() 方法。"""
    rdflib_store = store._get_store()
    rdflib_store.update(update_query)


def _sparql_select_graph(store, graph_uri: str, sparql: str) -> List[Dict[str, Any]]:
    """对指定的 named graph 执行 SPARQL SELECT。

    为什么不直接用 ``store.query(sparql, namespace=..., scope=...)``：
    ``graphdb_store.query`` 会构造 ``Graph(store=..., identifier=URIRef(graph_uri))``
    再调用 ``g.query(sparql)``。当 SPARQL 自身又含 ``GRAPH <...>`` 子句时，
    rdflib 的 SPARQLStore 会把 ``Graph(identifier)`` 的上下文限制与 ``GRAPH``
    子句叠加，导致结果集为空（实测在 GraphDB 上 POST class 后立即查不到）。

    解决方式：直接拿到 ``SPARQLUpdateStore`` 实例，构造一个 **不限定上下文**
    的 ``rdflib.Graph``，让 SPARQL 中的 ``GRAPH <{graph_uri}>`` 子句自身负责
    路由到正确的命名图。这与 GraphDB REST endpoint 的语义一致。

    对于 MemoryStore（本地存储），直接使用 store.query() 执行查询。
    """
    ds = None
    if hasattr(store, '_ds'):
        ds = store._ds
    elif hasattr(store, '_dataset'):
        ds = store._dataset
    elif hasattr(store, 'graph') and callable(getattr(store, 'graph', None)):
        from rdflib import Dataset
        ds = Dataset(store=store)
    
    if ds is not None:
        qres = ds.query(sparql)
        rows: List[Dict[str, Any]] = []
        rtype = getattr(qres, "type", "SELECT")
        if rtype == "SELECT":
            var_names = list(qres.vars) if hasattr(qres, "vars") and qres.vars else []
            for i, row in enumerate(qres):
                row_dict = {}
                for name in var_names:
                    val = row[name]
                    row_dict[str(name)] = val if val is not None else None
                rows.append({"row": i, "data": row_dict})
        elif rtype == "ASK":
            rows.append({"row": 0, "data": {"result": bool(getattr(qres, "askAnswer", False))}})
        elif rtype in ("CONSTRUCT", "DESCRIBE"):
            for i, triple in enumerate(qres):
                s, p, o = triple
                rows.append({"row": i, "data": {"s": str(s), "p": str(p), "o": str(o)}})
        return rows
    
    if hasattr(store, 'query') and not isinstance(getattr(store, 'query', None), str):
        return store.query(sparql, language="sparql")

    rows: List[Dict[str, Any]] = []
    return rows


# ── 路由分发 ──────────────────────────────────────────────────────────────────

def handle_get(handler, parsed) -> bool:
    """处理 /api/ontology/* GET 路由。返回 True 表示已处理。"""
    path = parsed.path
    try:
        if path == "/api/ontology/health":
            return _handle_health(handler)
        if path == "/api/ontology/scopes":
            return _handle_get_scopes(handler, parsed)
        if path == "/api/ontology/namespaces":
            return _handle_get_namespaces(handler, parsed)
        if path == "/api/ontology/graphs":
            return _handle_list_graphs(handler, parsed)
        if path == "/api/ontology/classes":
            return _handle_get_classes(handler, parsed)
        if path == "/api/ontology/properties":
            return _handle_get_properties(handler, parsed)
        if path == "/api/ontology/individuals":
            return _handle_get_individuals(handler, parsed)
        if path.startswith("/api/ontology/individuals/") and "/properties" in path:
            logger.debug("HANDLE_GET: _handle_get_individual_properties, path=%s", parsed.path)
            return _handle_get_individual_properties(handler, parsed)
        if path == "/api/ontology/export":
            return _handle_export(handler, parsed)
        if path == "/api/ontology/annotations":
            return _handle_get_annotations(handler, parsed)
        if path == "/api/ontology/comments":
            return _handle_get_comments(handler, parsed)
        if path == "/api/ontology/graph-overview":
            return _handle_get_graph_overview(handler, parsed)
        if path == "/api/ontology/queries":
            return _handle_get_queries(handler, parsed)
        if path.startswith("/api/ontology/queries/"):
            return _handle_get_queries(handler, parsed)
        return False
    except Exception as exc:
        logger.exception("Ontology API error: %s", exc)
        j(handler, {"error": "Internal server error"}, status=500)
        return True


def handle_post(handler, parsed) -> bool:
    """处理 /api/ontology/* POST/DELETE 路由。返回 True 表示已处理。"""
    path = parsed.path
    method = handler.command
    try:
        if path == "/api/ontology/classes" and method == "POST":
            return _handle_upsert_class(handler, parsed)
        if path.startswith("/api/ontology/classes/") and method == "POST":
            return _handle_upsert_class(handler, parsed)
        if path.startswith("/api/ontology/classes/") and method == "DELETE":
            return _handle_delete_class(handler, parsed)
        if path == "/api/ontology/properties" and method == "POST":
            return _handle_upsert_property(handler, parsed)
        if path.startswith("/api/ontology/properties/") and method == "POST":
            return _handle_upsert_property(handler, parsed)
        if path.startswith("/api/ontology/properties/") and method == "DELETE":
            return _handle_delete_property(handler, parsed)
        if path == "/api/ontology/individuals" and method == "POST":
            return _handle_upsert_individual(handler, parsed)
        if path.startswith("/api/ontology/individuals/") and "/properties" in path and method == "POST":
            return _handle_add_individual_property(handler, parsed)
        if path.startswith("/api/ontology/individuals/") and "/properties" in path and method == "DELETE":
            return _handle_remove_individual_property(handler, parsed)
        if path.startswith("/api/ontology/individuals/") and method == "POST":
            return _handle_upsert_individual(handler, parsed)
        if path.startswith("/api/ontology/individuals/") and method == "DELETE":
            return _handle_delete_individual(handler, parsed)
        if path == "/api/ontology/sparql" and method == "POST":
            return _handle_sparql_query(handler, parsed)
        if path == "/api/ontology/sparql/update" and method == "POST":
            return _handle_sparql_update(handler, parsed)
        if path == "/api/ontology/import" and method == "POST":
            return _handle_import(handler, parsed)
        if path == "/api/ontology/graphs" and method == "POST":
            return _handle_create_graph(handler, parsed)
        if path == "/api/ontology/graphs" and method == "DELETE":
            return _handle_delete_graph(handler, parsed)
        if path == "/api/ontology/annotations" and method == "POST":
            return _handle_upsert_annotation(handler, parsed)
        if path == "/api/ontology/annotations" and method == "DELETE":
            return _handle_delete_annotation(handler, parsed)
        if path == "/api/ontology/comments" and method == "POST":
            return _handle_upsert_comment(handler, parsed)
        if path.startswith("/api/ontology/comments/") and method == "DELETE":
            return _handle_delete_comment(handler, parsed)
        if path == "/api/ontology/queries" and method == "POST":
            return _handle_save_query(handler)
        if path.startswith("/api/ontology/queries/") and method == "DELETE":
            return _handle_delete_query(handler, parsed)
        if path == "/api/ontology/property/domain" and method == "POST":
            return _handle_add_property_domain(handler, parsed)
        if path == "/api/ontology/reason" and method == "POST":
            return _handle_reason(handler, parsed)
        return False
    except Exception as exc:
        logger.exception("Ontology API error: %s", exc)
        j(handler, {"error": "Internal server error"}, status=500)
        return True


# ── Health ───────────────────────────────────────────────────────────────────

def _handle_health(handler) -> bool:
    result = _health_check(handler)
    status_code = 200 if result["status"] == "ok" else 503
    j(handler, result, status=status_code)
    return True


# ── Scopes ───────────────────────────────────────────────────────────────────

def _handle_get_scopes(handler, parsed) -> bool:
    if _require_kg_ready(handler):
        return True
    scopes = _list_scopes(handler)
    j(handler, {"scopes": scopes})
    return True


# ── Namespaces ───────────────────────────────────────────────────────────────

def _handle_get_namespaces(handler, parsed) -> bool:
    if _require_kg_ready(handler):
        return True
    qs = parse_qs(parsed.query or "")
    scope = (qs.get("scope", [""])[0] or "").strip()
    if not scope:
        scope = resolve_scope_ontology(handler, parsed)
    store = _get_store()
    mods = _load_kg_modules()
    scope_mod = mods["scope"]

    namespaces = []
    for ns in ["schema-kg", "business-kg", "document-kg", "skills-kg"]:
        readonly = ns in _READONLY_NAMESPACES
        # 统计每个命名图的 triple 数量
        # 注意：必须用 _sparql_select_graph，否则 GRAPH 子句与 store 的 identifier
        # 上下文叠加会导致结果为空（见 _sparql_select_graph 的注释）。
        graph_uri = scope_mod.graph_uri(ns, scope=scope)
        try:
            rows = _sparql_select_graph(
                store, graph_uri,
                f"SELECT (COUNT(*) AS ?cnt) WHERE {{ GRAPH <{graph_uri}> {{ ?s ?p ?o }} }}",
            )
            count = int(rows[0].get("data", {}).get("cnt", 0) or 0) if rows else 0
        except Exception:
            count = 0
        namespaces.append({
            "name": ns,
            "readonly": readonly,
            "triples": count,
            "graph_uri": graph_uri,
        })
    j(handler, {"namespaces": namespaces})
    return True


# ── Classes ──────────────────────────────────────────────────────────────────

def _handle_get_classes(handler, parsed) -> bool:
    if _require_kg_ready(handler):
        return True
    qs = parse_qs(parsed.query or "")
    scope = resolve_scope_ontology(handler, parsed)
    namespace = (qs.get("namespace", ["schema-kg"])[0] or "schema-kg").strip()
    topic = (qs.get("topic", [""])[0] or "").strip() or None

    err = _validate_namespace(namespace)
    if err:
        return bad(handler, err, 400) and True

    try:
        store = _get_store()
        graph_uri = _get_graph_uri(namespace, scope, topic)

        sparql = f"""
        SELECT ?class ?label ?comment ?parent ?definition ?altLabel WHERE {{
          GRAPH <{graph_uri}> {{
            ?class a ?type .
            FILTER(?type = <http://www.w3.org/2002/07/owl#Class> || ?type = <http://www.w3.org/2000/01/rdf-schema#Class>)
            OPTIONAL {{ ?class <http://www.w3.org/2000/01/rdf-schema#label> ?label . }}
            OPTIONAL {{ ?class <http://www.w3.org/2000/01/rdf-schema#comment> ?comment . }}
            OPTIONAL {{ ?class <http://www.w3.org/2000/01/rdf-schema#subClassOf> ?parent . }}
            OPTIONAL {{ ?class <http://www.w3.org/2004/02/skos/core#definition> ?definition . }}
            OPTIONAL {{ ?class <http://www.w3.org/2004/02/skos/core#altLabel> ?altLabel . }}
          }}
        }}
        """
        rows = _sparql_select_graph(store, graph_uri, sparql)
        classes_data = {}
        for r in rows:
            data = r.get("data", {})
            class_uri = str(data.get("class", ""))
            if class_uri not in classes_data:
                classes_data[class_uri] = {
                    "class": class_uri,
                    "label": _clean_val(data.get("label")),
                    "comment": _clean_val(data.get("comment")),
                    "parent": _clean_val(data.get("parent")),
                    "definition": _clean_val(data.get("definition")),
                    "altLabels": [],
                }
            alt_label = data.get("altLabel")
            if alt_label:
                alt_label_str = _clean_val(alt_label)
                if alt_label_str and alt_label_str not in classes_data[class_uri]["altLabels"]:
                    classes_data[class_uri]["altLabels"].append(alt_label_str)
        classes = list(classes_data.values())
        j(handler, {"classes": classes, "namespace": namespace, "scope": scope})
    except Exception as e:
        import traceback
        error_msg = f"_handle_get_classes error: {str(e)}\n{traceback.format_exc()}"
        print(error_msg)
        j(handler, {"error": str(e), "detail": error_msg}, status=500)
    return True


def _handle_upsert_class(handler, parsed=None) -> bool:
    if _require_kg_ready(handler):
        return True
    body = read_body(handler)
    namespace = body.get("namespace", "schema-kg")
    err = _validate_namespace(namespace)
    if err:
        return bad(handler, err, 400) and True
    # v2: 用 resolve_scope_ontology 替代 body.get("scope")
    scope = resolve_scope_ontology(handler, parsed)
    if _check_write_allowed(handler, scope, namespace):
        return True

    topic = body.get("topic")
    uri = body.get("uri", "").strip()
    label = body.get("label", "").strip()
    comment = body.get("comment", "").strip()
    parent = body.get("parent", "").strip() or body.get("parent_uri", "").strip()

    alt_labels = body.get("altLabels", [])
    definition = body.get("definition", "").strip()

    # v3: 严格 URI 验证（支持 localName 或完整 URI）
    if not uri:
        return bad(handler, "uri is required", 400) and True
    err = _validate_uri_strict(uri, required=True)
    if err:
        return bad(handler, err, 400) and True
    err = _validate_label(label)
    if err:
        return bad(handler, err, 400) and True
    # v3: localName → 完整 URI 拼接
    uri = _build_full_uri(uri, scope, namespace, topic)
    if parent:
        err = _validate_uri_strict(parent, required=False)
        if err:
            return bad(handler, "invalid parent: " + err, 400) and True
        parent = _build_full_uri(parent, scope, namespace, topic)
    if _validate_uri_or_bad(handler, uri, "uri"):
        return True
    if parent and _validate_uri_or_bad(handler, parent, "parent"):
        return True

    store = _get_store()
    graph_uri = _get_graph_uri(namespace, scope, topic)
    logger.info(f"_handle_upsert_class: namespace={namespace}, scope={scope}, topic={topic}, graph_uri={graph_uri}")

    # 先删除该 URI 的现有三元组（保留 rdf:type 如果已存在），再插入新数据
    delete_q = f"""
    DELETE WHERE {{ GRAPH <{graph_uri}> {{ <{uri}> ?p ?o }} }}
    """
    _sparql_update(store, delete_q)

    # 插入新三元组
    triples = [f"<{uri}> a <http://www.w3.org/2002/07/owl#Class> ."]
    if label:
        triples.append(f'<{uri}> <http://www.w3.org/2000/01/rdf-schema#label> "{_sparql_escape(label)}" .')
    if comment:
        triples.append(f'<{uri}> <http://www.w3.org/2000/01/rdf-schema#comment> "{_sparql_escape(comment)}" .')
    if parent:
        triples.append(f"<{uri}> <http://www.w3.org/2000/01/rdf-schema#subClassOf> <{parent}> .")
    if definition:
        triples.append(f'<{uri}> <http://www.w3.org/2004/02/skos/core#definition> "{_sparql_escape(definition)}" .')
    for alt_label in alt_labels:
        if alt_label.strip():
            triples.append(f'<{uri}> <http://www.w3.org/2004/02/skos/core#altLabel> "{_sparql_escape(alt_label.strip())}" .')

    insert_q = f"""
    INSERT DATA {{ GRAPH <{graph_uri}> {{ {' '.join(triples)} }} }}
    """
    _sparql_update(store, insert_q)
    j(handler, {"ok": True, "uri": uri})
    return True


def _handle_delete_class(handler, parsed) -> bool:
    if _require_kg_ready(handler):
        return True
    qs = parse_qs(parsed.query or "")
    namespace = (qs.get("namespace", ["schema-kg"])[0] or "schema-kg").strip()
    err = _validate_namespace(namespace)
    if err:
        return bad(handler, err, 400) and True
    # v2: scope 由 resolve_scope_ontology 决定（?scope= 仅管理员覆盖）
    scope = resolve_scope_ontology(handler, parsed)
    if _check_write_allowed(handler, scope, namespace):
        return True

    topic = (qs.get("topic", [""])[0] or "").strip() or None
    # 从 path 提取 uri: /api/ontology/classes/<uri>
    uri = unquote(parsed.path.split("/api/ontology/classes/", 1)[1]) if "/api/ontology/classes/" in parsed.path else ""
    if _validate_uri_or_bad(handler, uri, "uri"):
        return True

    store = _get_store()
    graph_uri = _get_graph_uri(namespace, scope, topic)
    delete_q = f"""
    DELETE WHERE {{ GRAPH <{graph_uri}> {{ <{uri}> ?p ?o }} }}
    """
    _sparql_update(store, delete_q)
    j(handler, {"ok": True, "deleted": uri})
    return True


# ── Properties ───────────────────────────────────────────────────────────────

def _handle_get_properties(handler, parsed) -> bool:
    if _require_kg_ready(handler):
        return True
    qs = parse_qs(parsed.query or "")
    scope = resolve_scope_ontology(handler, parsed)
    namespace = (qs.get("namespace", ["schema-kg"])[0] or "schema-kg").strip()
    topic = (qs.get("topic", [""])[0] or "").strip() or None

    err = _validate_namespace(namespace)
    if err:
        return bad(handler, err, 400) and True

    store = _get_store()
    graph_uri = _get_graph_uri(namespace, scope, topic)

    sparql = f"""
    SELECT ?prop ?label ?comment ?ptype ?domain ?range ?parent 
           ?transitive ?symmetric ?reflexive ?functional ?inverseFunctional ?inverseOf
           ?minCardinality ?maxCardinality ?cardinality ?definition ?altLabel WHERE {{
      GRAPH <{graph_uri}> {{
        {{ ?prop a <http://www.w3.org/2002/07/owl#DatatypeProperty> . BIND("DatatypeProperty" AS ?ptype) }}
        UNION
        {{ ?prop a <http://www.w3.org/2002/07/owl#ObjectProperty> . BIND("ObjectProperty" AS ?ptype) }}
        UNION
        {{ ?prop a <http://www.w3.org/1999/02/22-rdf-syntax-ns#Property> . BIND("Property" AS ?ptype) }}
        OPTIONAL {{ ?prop <http://www.w3.org/2000/01/rdf-schema#label> ?label . }}
        OPTIONAL {{ ?prop <http://www.w3.org/2000/01/rdf-schema#comment> ?comment . }}
        OPTIONAL {{ ?prop <http://www.w3.org/2000/01/rdf-schema#domain> ?domain . }}
        OPTIONAL {{ ?prop <http://www.w3.org/2000/01/rdf-schema#range> ?range . }}
        OPTIONAL {{ ?prop <http://www.w3.org/2000/01/rdf-schema#subPropertyOf> ?parent . }}
        OPTIONAL {{ ?prop a <http://www.w3.org/2002/07/owl#TransitiveProperty> . BIND(true AS ?transitive) }}
        OPTIONAL {{ ?prop a <http://www.w3.org/2002/07/owl#SymmetricProperty> . BIND(true AS ?symmetric) }}
        OPTIONAL {{ ?prop a <http://www.w3.org/2002/07/owl#ReflexiveProperty> . BIND(true AS ?reflexive) }}
        OPTIONAL {{ ?prop a <http://www.w3.org/2002/07/owl#FunctionalProperty> . BIND(true AS ?functional) }}
        OPTIONAL {{ ?prop a <http://www.w3.org/2002/07/owl#InverseFunctionalProperty> . BIND(true AS ?inverseFunctional) }}
        OPTIONAL {{ ?prop <http://www.w3.org/2002/07/owl#inverseOf> ?inverseOf . }}
        OPTIONAL {{ ?prop <http://www.w3.org/2002/07/owl#minCardinality> ?minCardinality . }}
        OPTIONAL {{ ?prop <http://www.w3.org/2002/07/owl#maxCardinality> ?maxCardinality . }}
        OPTIONAL {{ ?prop <http://www.w3.org/2002/07/owl#cardinality> ?cardinality . }}
        OPTIONAL {{ ?prop <http://www.w3.org/2004/02/skos/core#definition> ?definition . }}
        OPTIONAL {{ ?prop <http://www.w3.org/2004/02/skos/core#altLabel> ?altLabel . }}
      }}
    }}
    """
    rows = _sparql_select_graph(store, graph_uri, sparql)
    props_data = {}
    for r in rows:
        data = r.get("data", {})
        prop_uri = str(data.get("prop", ""))
        if prop_uri not in props_data:
            props_data[prop_uri] = {
                "prop": prop_uri,
                "label": _clean_val(data.get("label")),
                "comment": _clean_val(data.get("comment")),
                "ptype": _clean_val(data.get("ptype")),
                "domain": _clean_val(data.get("domain")),
                "range": _clean_val(data.get("range")),
                "parent": _clean_val(data.get("parent")),
                "transitive": bool(data.get("transitive")),
                "symmetric": bool(data.get("symmetric")),
                "reflexive": bool(data.get("reflexive")),
                "functional": bool(data.get("functional")),
                "inverseFunctional": bool(data.get("inverseFunctional")),
                "inverseOf": _clean_val(data.get("inverseOf")),
                "minCardinality": int(data.get("minCardinality")) if data.get("minCardinality") else None,
                "maxCardinality": int(data.get("maxCardinality")) if data.get("maxCardinality") else None,
                "cardinality": int(data.get("cardinality")) if data.get("cardinality") else None,
                "definition": _clean_val(data.get("definition")),
                "altLabels": [],
            }
        alt_label = data.get("altLabel")
        if alt_label:
            alt_label_str = _clean_val(alt_label)
            if alt_label_str and alt_label_str not in props_data[prop_uri]["altLabels"]:
                props_data[prop_uri]["altLabels"].append(alt_label_str)
    properties = list(props_data.values())
    j(handler, {"properties": properties, "namespace": namespace, "scope": scope})
    return True


def _handle_add_property_domain(handler, parsed) -> bool:
    """POST /api/ontology/property/domain

    为属性添加 domain（rdfs:domain）声明，使当前选中的类成为该属性的主语类型。
    可选 range（rdfs:range）。

    Body: {prop_uri, domain_uri, range_uri?, namespace, scope, topic?}
    """
    if _require_kg_ready(handler):
        return True
    body = read_body(handler)
    namespace = body.get("namespace", "schema-kg")
    err = _validate_namespace(namespace)
    if err:
        return bad(handler, err, 400) and True
    scope = body.get("scope", "").strip() or resolve_scope_ontology(handler, parsed)
    if _check_write_allowed(handler, scope, namespace):
        return True

    topic = body.get("topic") or body.get("sub_scope")
    prop_uri = (body.get("prop_uri", "") or "").strip()
    domain_uri = (body.get("domain_uri", "") or "").strip()
    range_uri = (body.get("range_uri", "") or "").strip()

    if not prop_uri:
        return bad(handler, "prop_uri is required", 400) and True
    if not domain_uri:
        return bad(handler, "domain_uri is required", 400) and True

    for fname, fval in [("prop_uri", prop_uri), ("domain_uri", domain_uri)]:
        if _validate_uri_or_bad(handler, fval, fname):
            return True
    if range_uri and _validate_uri_or_bad(handler, range_uri, "range_uri"):
        return True

    store = _get_store()
    graph_uri = _get_graph_uri(namespace, scope, topic)

    # 先删除该属性已有的 domain/range 三元组，再插入新的
    del_domain = f"DELETE WHERE {{ GRAPH <{graph_uri}> {{ <{prop_uri}> <http://www.w3.org/2000/01/rdf-schema#domain> ?o }} }}"
    _sparql_update(store, del_domain)
    if range_uri:
        del_range = f"DELETE WHERE {{ GRAPH <{graph_uri}> {{ <{prop_uri}> <http://www.w3.org/2000/01/rdf-schema#range> ?o }} }}"
        _sparql_update(store, del_range)

    triples = [f"<{prop_uri}> <http://www.w3.org/2000/01/rdf-schema#domain> <{domain_uri}> ."]
    if range_uri:
        triples.append(f"<{prop_uri}> <http://www.w3.org/2000/01/rdf-schema#range> <{range_uri}> .")
    insert_q = f"INSERT DATA {{ GRAPH <{graph_uri}> {{ {' '.join(triples)} }} }}"
    _sparql_update(store, insert_q)

    j(handler, {"ok": True, "prop_uri": prop_uri, "domain_uri": domain_uri, "range_uri": range_uri or None})
    return True


def _handle_upsert_property(handler, parsed=None) -> bool:
    if _require_kg_ready(handler):
        return True
    body = read_body(handler)
    namespace = body.get("namespace", "schema-kg")
    err = _validate_namespace(namespace)
    if err:
        return bad(handler, err, 400) and True
    # v2: scope 与写保护
    scope = resolve_scope_ontology(handler, parsed)
    if _check_write_allowed(handler, scope, namespace):
        return True

    topic = body.get("topic")
    uri = body.get("uri", "").strip()
    label = body.get("label", "").strip()
    comment = body.get("comment", "").strip()
    ptype = body.get("type", "DatatypeProperty").strip()
    domain = body.get("domain", "").strip()
    range_ = body.get("range", "").strip()
    parent = body.get("parent", "").strip()

    transitive = body.get("transitive", False)
    symmetric = body.get("symmetric", False)
    reflexive = body.get("reflexive", False)
    functional = body.get("functional", False)
    inverse_functional = body.get("inverseFunctional", False)
    inverse_of = body.get("inverseOf", "").strip()

    min_cardinality = body.get("minCardinality", None)
    max_cardinality = body.get("maxCardinality", None)
    cardinality = body.get("cardinality", None)

    alt_labels = body.get("altLabels", [])
    definition = body.get("definition", "").strip()

    # v3: 严格 URI 验证
    if not uri:
        return bad(handler, "uri is required", 400) and True
    err = _validate_uri_strict(uri, required=True)
    if err:
        return bad(handler, err, 400) and True
    err = _validate_label(label)
    if err:
        return bad(handler, err, 400) and True
    uri = _build_full_uri(uri, scope, namespace, topic)
    for fname, fval in [("domain", domain), ("range", range_), ("parent", parent), ("inverseOf", inverse_of)]:
        if fval:
            err = _validate_uri_strict(fval, required=False)
            if err:
                return bad(handler, "invalid " + fname + ": " + err, 400) and True
    domain = _build_full_uri(domain, scope, namespace, topic) if domain else ""
    range_ = _build_full_uri(range_, scope, namespace, topic) if range_ else ""
    parent = _build_full_uri(parent, scope, namespace, topic) if parent else ""
    inverse_of = _build_full_uri(inverse_of, scope, namespace, topic) if inverse_of else ""
    if _validate_uri_or_bad(handler, uri, "uri"):
        return True
    if domain and _validate_uri_or_bad(handler, domain, "domain"):
        return True
    if range_ and _validate_uri_or_bad(handler, range_, "range"):
        return True
    if parent and _validate_uri_or_bad(handler, parent, "parent"):
        return True
    if inverse_of and _validate_uri_or_bad(handler, inverse_of, "inverseOf"):
        return True

    store = _get_store()
    graph_uri = _get_graph_uri(namespace, scope, topic)

    type_map = {
        "DatatypeProperty": "http://www.w3.org/2002/07/owl#DatatypeProperty",
        "ObjectProperty": "http://www.w3.org/2002/07/owl#ObjectProperty",
        "Property": "http://www.w3.org/1999/02/22-rdf-syntax-ns#Property",
    }
    type_uri = type_map.get(ptype, type_map["DatatypeProperty"])

    delete_q = f"DELETE WHERE {{ GRAPH <{graph_uri}> {{ <{uri}> ?p ?o }} }}"
    _sparql_update(store, delete_q)

    triples = [f"<{uri}> a <{type_uri}> ."]
    if label:
        triples.append(f'<{uri}> <http://www.w3.org/2000/01/rdf-schema#label> "{_sparql_escape(label)}" .')
    if comment:
        triples.append(f'<{uri}> <http://www.w3.org/2000/01/rdf-schema#comment> "{_sparql_escape(comment)}" .')
    if domain:
        triples.append(f"<{uri}> <http://www.w3.org/2000/01/rdf-schema#domain> <{domain}> .")
    if range_:
        triples.append(f"<{uri}> <http://www.w3.org/2000/01/rdf-schema#range> <{range_}> .")
    if parent:
        triples.append(f"<{uri}> <http://www.w3.org/2000/01/rdf-schema#subPropertyOf> <{parent}> .")

    if transitive:
        triples.append(f"<{uri}> a <http://www.w3.org/2002/07/owl#TransitiveProperty> .")
    if symmetric:
        triples.append(f"<{uri}> a <http://www.w3.org/2002/07/owl#SymmetricProperty> .")
    if reflexive:
        triples.append(f"<{uri}> a <http://www.w3.org/2002/07/owl#ReflexiveProperty> .")
    if functional:
        triples.append(f"<{uri}> a <http://www.w3.org/2002/07/owl#FunctionalProperty> .")
    if inverse_functional:
        triples.append(f"<{uri}> a <http://www.w3.org/2002/07/owl#InverseFunctionalProperty> .")
    if inverse_of:
        triples.append(f"<{uri}> <http://www.w3.org/2002/07/owl#inverseOf> <{inverse_of}> .")

    if min_cardinality is not None and min_cardinality > 0:
        triples.append(f"<{uri}> <http://www.w3.org/2002/07/owl#minCardinality> {min_cardinality} .")
    if max_cardinality is not None and max_cardinality > 0:
        triples.append(f"<{uri}> <http://www.w3.org/2002/07/owl#maxCardinality> {max_cardinality} .")
    if cardinality is not None and cardinality > 0:
        triples.append(f"<{uri}> <http://www.w3.org/2002/07/owl#cardinality> {cardinality} .")

    if definition:
        triples.append(f'<{uri}> <http://www.w3.org/2004/02/skos/core#definition> "{_sparql_escape(definition)}" .')
    for alt_label in alt_labels:
        if alt_label.strip():
            triples.append(f'<{uri}> <http://www.w3.org/2004/02/skos/core#altLabel> "{_sparql_escape(alt_label.strip())}" .')

    insert_q = f"INSERT DATA {{ GRAPH <{graph_uri}> {{ {' '.join(triples)} }} }}"
    _sparql_update(store, insert_q)
    j(handler, {"ok": True, "uri": uri})
    return True


def _handle_delete_property(handler, parsed) -> bool:
    if _require_kg_ready(handler):
        return True
    qs = parse_qs(parsed.query or "")
    namespace = (qs.get("namespace", ["schema-kg"])[0] or "schema-kg").strip()
    err = _validate_namespace(namespace)
    if err:
        return bad(handler, err, 400) and True
    # v2: scope 与写保护
    scope = resolve_scope_ontology(handler, parsed)
    if _check_write_allowed(handler, scope, namespace):
        return True

    topic = (qs.get("topic", [""])[0] or "").strip() or None
    uri = unquote(parsed.path.split("/api/ontology/properties/", 1)[1]) if "/api/ontology/properties/" in parsed.path else ""
    if _validate_uri_or_bad(handler, uri, "uri"):
        return True

    store = _get_store()
    graph_uri = _get_graph_uri(namespace, scope, topic)
    _sparql_update(store, f"DELETE WHERE {{ GRAPH <{graph_uri}> {{ <{uri}> ?p ?o }} }}")
    j(handler, {"ok": True, "deleted": uri})
    return True


# ── Individuals ──────────────────────────────────────────────────────────────

def _handle_get_individuals(handler, parsed) -> bool:
    if _require_kg_ready(handler):
        return True
    qs = parse_qs(parsed.query or "")
    scope = resolve_scope_ontology(handler, parsed)
    namespace = (qs.get("namespace", ["business-kg"])[0] or "business-kg").strip()
    topic = (qs.get("topic", [""])[0] or "").strip() or None

    err = _validate_namespace(namespace)
    if err:
        return bad(handler, err, 400) and True

    store = _get_store()
    graph_uri = _get_graph_uri(namespace, scope, topic)

    sparql = f"""
    SELECT ?ind ?label ?comment ?type WHERE {{
      GRAPH <{graph_uri}> {{
        ?ind a ?type .
        FILTER(?type != <http://www.w3.org/2002/07/owl#Class> && ?type != <http://www.w3.org/2000/01/rdf-schema#Class> && ?type != <http://www.w3.org/2002/07/owl#DatatypeProperty> && ?type != <http://www.w3.org/2002/07/owl#ObjectProperty> && ?type != <http://www.w3.org/1999/02/22-rdf-syntax-ns#Property> && ?type != <http://www.w3.org/2002/07/owl#Ontology>)
        OPTIONAL {{ ?ind <http://www.w3.org/2000/01/rdf-schema#label> ?label . }}
        OPTIONAL {{ ?ind <http://www.w3.org/2000/01/rdf-schema#comment> ?comment . }}
      }}
    }} LIMIT 500
    """
    rows = _sparql_select_graph(store, graph_uri, sparql)

    individuals = []
    for r in rows:
        data = r.get("data", {})
        individuals.append({
            "ind": _clean_val(data.get("ind")),
            "label": _clean_val(data.get("label")),
            "comment": _clean_val(data.get("comment")),
            "type": _clean_val(data.get("type")),
        })
    
    j(handler, {"individuals": individuals, "namespace": namespace, "scope": scope})
    return True


def _handle_upsert_individual(handler, parsed=None) -> bool:
    if _require_kg_ready(handler):
        return True
    body = read_body(handler)
    
    qs = parse_qs(parsed.query or "") if parsed else {}
    namespace = qs.get("namespace", [None])[0] or body.get("namespace", "business-kg")
    err = _validate_namespace(namespace)
    if err:
        return bad(handler, err, 400) and True
    # v2: scope 与写保护
    scope = resolve_scope_ontology(handler, parsed)
    if _check_write_allowed(handler, scope, namespace):
        return True

    topic = body.get("topic")
    uri = body.get("uri", "").strip()
    label = body.get("label", "").strip()
    comment = body.get("comment", "").strip()
    type_ = body.get("type", "").strip() or body.get("class_uri", "").strip()

    # v3: 严格 URI 验证
    if not uri:
        return bad(handler, "uri is required", 400) and True
    err = _validate_uri_strict(uri, required=True)
    if err:
        return bad(handler, err, 400) and True
    err = _validate_label(label)
    if err:
        return bad(handler, err, 400) and True
    uri = _build_full_uri(uri, scope, namespace, topic)
    if type_:
        err = _validate_uri_strict(type_, required=False)
        if err:
            return bad(handler, "invalid type: " + err, 400) and True
        type_ = _build_full_uri(type_, scope, namespace, topic)
    if _validate_uri_or_bad(handler, uri, "uri"):
        return True
    if type_ and _validate_uri_or_bad(handler, type_, "type"):
        return True

    store = _get_store()
    graph_uri = _get_graph_uri(namespace, scope, topic)

    delete_q = f"DELETE WHERE {{ GRAPH <{graph_uri}> {{ <{uri}> ?p ?o }} }}"
    _sparql_update(store, delete_q)

    triples = []
    if type_:
        triples.append(f"<{uri}> a <{type_}> .")
    if label:
        triples.append(f'<{uri}> <http://www.w3.org/2000/01/rdf-schema#label> "{_sparql_escape(label)}" .')
    if comment:
        triples.append(f'<{uri}> <http://www.w3.org/2000/01/rdf-schema#comment> "{_sparql_escape(comment)}" .')

    if triples:
        insert_q = f"INSERT DATA {{ GRAPH <{graph_uri}> {{ {' '.join(triples)} }} }}"
        _sparql_update(store, insert_q)
    j(handler, {"ok": True, "uri": uri})
    return True


def _handle_delete_individual(handler, parsed) -> bool:
    if _require_kg_ready(handler):
        return True
    qs = parse_qs(parsed.query or "")
    namespace = (qs.get("namespace", ["business-kg"])[0] or "business-kg").strip()
    err = _validate_namespace(namespace)
    if err:
        return bad(handler, err, 400) and True
    # v2: scope 与写保护
    scope = resolve_scope_ontology(handler, parsed)
    if _check_write_allowed(handler, scope, namespace):
        return True

    topic = (qs.get("topic", [""])[0] or "").strip() or None
    uri = unquote(parsed.path.split("/api/ontology/individuals/", 1)[1]) if "/api/ontology/individuals/" in parsed.path else ""
    if _validate_uri_or_bad(handler, uri, "uri"):
        return True

    store = _get_store()
    graph_uri = _get_graph_uri(namespace, scope, topic)
    _sparql_update(store, f"DELETE WHERE {{ GRAPH <{graph_uri}> {{ <{uri}> ?p ?o }} }}")
    j(handler, {"ok": True, "deleted": uri})
    return True


def _handle_get_individual_properties(handler, parsed) -> bool:
    if _require_kg_ready(handler):
        return True
    qs = parse_qs(parsed.query or "")
    namespace = (qs.get("namespace", ["business-kg"])[0] or "business-kg").strip()
    err = _validate_namespace(namespace)
    if err:
        return bad(handler, err, 400) and True

    scope = resolve_scope_ontology(handler, parsed)
    topic = (qs.get("topic", [""])[0] or "").strip() or None

    path_part = parsed.path.split("/api/ontology/individuals/", 1)[1]
    uri = path_part.split("/properties", 1)[0]
    uri = unquote(uri)
    if _validate_uri_or_bad(handler, uri, "uri"):
        return True

    store = _get_store()
    graph_uri = _get_graph_uri(namespace, scope, topic)

    query = f"""
        SELECT ?p ?o ?is_literal
        WHERE {{
            GRAPH <{graph_uri}> {{
                <{uri}> ?p ?o .
                FILTER(?p != <http://www.w3.org/1999/02/22-rdf-syntax-ns#type>)
                FILTER(?p != <http://www.w3.org/2000/01/rdf-schema#label>)
                FILTER(?p != <http://www.w3.org/2000/01/rdf-schema#comment>)
                BIND(IF(ISLITERAL(?o), "true", "false") AS ?is_literal)
            }}
        }}
    """

    rows = _sparql_select_graph(store, graph_uri, query)
    properties = []
    for row in rows:
        data = row.get("data", {})
        p = str(data.get("p")) if data.get("p") else ""
        o = str(data.get("o")) if data.get("o") else ""
        # Prefer the SPARQL ISLITERAL() binding; fall back to string
        # heuristic only when the binding is absent.
        raw_is_literal = data.get("is_literal")
        if raw_is_literal is not None:
            is_literal = str(raw_is_literal).lower() == "true"
        else:
            is_literal = not (o.startswith("http://") or o.startswith("urn:"))
        properties.append({
            "predicate": p,
            "value": o,
            "is_literal": is_literal,
        })

    j(handler, {"ok": True, "properties": properties})
    return True


def _handle_add_individual_property(handler, parsed) -> bool:
    if _require_kg_ready(handler):
        return True
    qs = parse_qs(parsed.query or "")
    namespace = (qs.get("namespace", ["business-kg"])[0] or "business-kg").strip()
    err = _validate_namespace(namespace)
    if err:
        return bad(handler, err, 400) and True

    scope = resolve_scope_ontology(handler, parsed)
    if _check_write_allowed(handler, scope, namespace):
        return True

    topic = (qs.get("topic", [""])[0] or "").strip() or None
    body = read_body(handler)

    path_part = parsed.path.split("/api/ontology/individuals/", 1)[1]
    uri = path_part.split("/properties", 1)[0]
    uri = unquote(uri)
    if _validate_uri_or_bad(handler, uri, "uri"):
        return True

    predicate = body.get("predicate", "").strip()
    value = body.get("value", "").strip()
    is_literal = body.get("is_literal", True)

    if not predicate or not value:
        return bad(handler, "predicate and value are required", 400) and True
    # Validate predicate as URI to prevent SPARQL injection
    if _validate_uri_or_bad(handler, predicate, "predicate"):
        return True
    # When is_literal is False, value is used as a URI reference
    if not is_literal and _validate_uri_or_bad(handler, value, "value"):
        return True

    store = _get_store()
    graph_uri = _get_graph_uri(namespace, scope, topic)

    from rdflib import URIRef
    object_val = f'"{_sparql_escape(value)}"' if is_literal else f"<{value}>"
    triples = f"<{uri}> <{predicate}> {object_val} ."
    _sparql_update(store, f"INSERT DATA {{ GRAPH <{graph_uri}> {{ {triples} }} }}")

    j(handler, {"ok": True})
    return True


def _handle_remove_individual_property(handler, parsed) -> bool:
    if _require_kg_ready(handler):
        return True
    qs = parse_qs(parsed.query or "")
    namespace = (qs.get("namespace", ["business-kg"])[0] or "business-kg").strip()
    err = _validate_namespace(namespace)
    if err:
        return bad(handler, err, 400) and True

    scope = resolve_scope_ontology(handler, parsed)
    if _check_write_allowed(handler, scope, namespace):
        return True

    topic = (qs.get("topic", [""])[0] or "").strip() or None
    body = read_body(handler)

    path_part = parsed.path.split("/api/ontology/individuals/", 1)[1]
    uri = path_part.split("/properties", 1)[0]
    uri = unquote(uri)
    if _validate_uri_or_bad(handler, uri, "uri"):
        return True

    predicate = body.get("predicate", "").strip()
    value = body.get("value", "").strip()
    is_literal = body.get("is_literal", True)

    if not predicate or not value:
        return bad(handler, "predicate and value are required", 400) and True
    # Validate predicate as URI to prevent SPARQL injection
    if _validate_uri_or_bad(handler, predicate, "predicate"):
        return True
    # When is_literal is False, value is used as a URI reference
    if not is_literal and _validate_uri_or_bad(handler, value, "value"):
        return True

    store = _get_store()
    graph_uri = _get_graph_uri(namespace, scope, topic)

    if is_literal:
        delete_q = f'DELETE DATA {{ GRAPH <{graph_uri}> {{ <{uri}> <{predicate}> "{_sparql_escape(value)}" . }} }}'
    else:
        delete_q = f'DELETE DATA {{ GRAPH <{graph_uri}> {{ <{uri}> <{predicate}> <{value}> . }} }}'

    _sparql_update(store, delete_q)
    j(handler, {"ok": True})
    return True


# ── SPARQL ───────────────────────────────────────────────────────────────────

def _handle_sparql_query(handler, parsed=None) -> bool:
    if _require_kg_ready(handler):
        return True
    body = read_body(handler)
    namespace = body.get("namespace", "schema-kg")
    query = body.get("query", "").strip()
    topic = body.get("topic")
    scope = body.get("scope")
    
    if not scope:
        scope = resolve_scope_ontology(handler, parsed)

    if not query:
        return bad(handler, "query is required", 400) and True

    err = _validate_namespace(namespace)
    if err:
        return bad(handler, err, 400) and True

    try:
        store = _get_store()
        graph_uri = _get_graph_uri(namespace, scope, topic)

        import re as _re
        if not query.strip().upper().startswith("CONSTRUCT") and not query.strip().upper().startswith("DESCRIBE"):
            if not _re.search(r'\bGRAPH\s+<', query, _re.IGNORECASE):
                query = query.replace('WHERE {', f'WHERE {{ GRAPH <{graph_uri}> {{')
                # WHERE 块结束 } 需要多闭合一个 } 来关闭注入的 GRAPH { }
                # 用 flag 追踪是否已通过后缀关键字闭合
                _injected = 'GRAPH <' + graph_uri + '>' in query
                if _injected:
                    # 用 lookahead 找到 WHERE 块结束的 }（后跟后缀关键字），只多加一个 }
                    if _re.search(r'\}\s*(?:LIMIT|OFFSET|ORDER\s+BY|GROUP\s+BY|HAVING|VALUES)\b',
                                  query, _re.IGNORECASE):
                        query = _re.sub(r'\}(?=\s*(?:LIMIT|OFFSET|ORDER\s+BY|GROUP\s+BY|HAVING|VALUES)\b)',
                                        '}}', query, count=1, flags=_re.IGNORECASE)
                    elif query.endswith('}'):
                        query = query[:-1] + '}}'
                    else:
                        query = query + '}}'

        # 使用与 graph-overview 相同的查询方式
        rows = _sparql_select_graph(store, graph_uri, query)

        # Determine result format from the SPARQL query keywords rather
        # than from data-shape heuristics, which would misdetect SELECT
        # queries whose column names happen to be "result", "s"/"p"/"o".
        qtype = query.strip().upper()
        is_ask = qtype.startswith("ASK")
        is_construct = qtype.startswith("CONSTRUCT") or qtype.startswith("DESCRIBE")

        if is_ask and rows:
            data = rows[0].get("data", {})
            j(handler, {"head": {}, "boolean": bool(data.get("result", False))})
            return True

        if is_construct:
            triples = []
            for row in rows:
                data = row.get("data", {})
                s_val = str(data.get("s", ""))
                p_val = str(data.get("p", ""))
                o_val = str(data.get("o", ""))
                s_type = "uri" if (s_val.startswith("http://") or s_val.startswith("urn:")) else "bnode"
                o_type = "uri" if (o_val.startswith("http://") or o_val.startswith("urn:")) else ("bnode" if o_val.startswith("_:") else "literal")
                triples.append({
                    "s": {"type": s_type, "value": s_val},
                    "p": {"type": "uri", "value": p_val},
                    "o": {"type": o_type, "value": o_val},
                })
            j(handler, {"head": {}, "results": {"bindings": triples}})
            return True

        # SELECT query (default) — standard SPARQL JSON bindings
        var_names = []
        bindings = []
        for row in rows:
            data = row.get("data", {})
            if not var_names:
                var_names = list(data.keys())
            binding = {}
            for name in var_names:
                val = data.get(name)
                if val is None:
                    continue
                val_str = str(val)
                if val_str.startswith("http://") or val_str.startswith("urn:"):
                    binding[name] = {"type": "uri", "value": val_str}
                elif val_str.startswith("_:"):
                    binding[name] = {"type": "bnode", "value": val_str}
                else:
                    binding[name] = {"type": "literal", "value": val_str}
            bindings.append(binding)

        j(handler, {"head": {"vars": [str(v) for v in var_names]}, "results": {"bindings": bindings}})
        return True
    except Exception as e:
        import traceback
        traceback.print_exc()
        return bad(handler, f"SPARQL query error: {str(e)}", 500) and True
    return True


def _handle_sparql_update(handler, parsed=None) -> bool:
    if _require_kg_ready(handler):
        return True
    body = read_body(handler)
    namespace = body.get("namespace", "schema-kg")
    update = body.get("update", "").strip() or body.get("query", "").strip()

    if not update:
        return bad(handler, "update is required", 400) and True

    err = _validate_namespace(namespace)
    if err:
        return bad(handler, err, 400) and True
    # v2: scope 与写保护（拒绝 DROP ALL / CLEAR ALL）
    scope = resolve_scope_ontology(handler, parsed)
    if _check_write_allowed(handler, scope, namespace):
        return True
    if _sparql_update_is_destructive_global(update):
        return bad(handler, "destructive global SPARQL update (DROP ALL/CLEAR ALL) is forbidden", 403) and True

    store = _get_store()
    _sparql_update(store, update)
    j(handler, {"ok": True})
    return True


def _sparql_update_is_destructive_global(update: str) -> bool:
    """检测会破坏整个 store 的危险操作（DROP ALL / CLEAR ALL）。"""
    upper = re.sub(r'\s+', ' ', update.upper())
    return bool(re.search(r'\b(DROP|CLEAR)\s+(ALL|DEFAULT)\b', upper))


# ── Import / Export ──────────────────────────────────────────────────────────

# RDF 格式映射：将用户传入的 fmt 标识映射到 rdflib.parse/serialize 接受的格式名。
# - "owl" / "owlxml" / "rdf" / "rdfxml" → rdflib 的 "xml"
# - "nt" → N-Triples
# - "jsonld" → JSON-LD
# - "turtle" / "ttl" → Turtle
_RDF_FORMAT_MAP = {
    "turtle": "turtle", "ttl": "turtle",
    "owl": "xml", "owlxml": "xml", "rdf": "xml", "rdfxml": "xml",
    "nt": "nt", "ntriples": "nt",
    "jsonld": "json-ld",
}

# 通过文件扩展名猜测 RDF 格式（用于 multipart 上传时文件名后缀判定）
_EXT_FORMAT_MAP = {
    ".ttl": "turtle", ".turtle": "turtle",
    ".owl": "xml", ".rdf": "xml", ".xml": "xml",
    ".nt": "nt", ".ntriples": "nt",
    ".jsonld": "json-ld", ".json": "json-ld",
}


def _guess_rdf_format(filename: str, fmt_hint: str = "") -> str:
    """根据文件名扩展名或格式提示推断 rdflib 格式名。"""
    if fmt_hint:
        mapped = _RDF_FORMAT_MAP.get(fmt_hint.lower().strip())
        if mapped:
            return mapped
    if filename:
        import os as _os
        ext = _os.path.splitext(filename)[1].lower()
        if ext in _EXT_FORMAT_MAP:
            return _EXT_FORMAT_MAP[ext]
    return "turtle"  # 默认 Turtle


def _handle_import(handler, parsed) -> bool:
    """v2: 支持两种上传方式：
    1) multipart/form-data：file 字段（RDF/OWL 文件）+ 表单字段 scope/namespace/sub_scope/mode
    2) application/json：与 v1 兼容，body.content 字段为 RDF 文本

    mode：merge（默认，追加）或 replace（先清空目标图再写入）
    """
    if _require_kg_ready(handler):
        return True

    content_type = handler.headers.get("Content-Type", "")
    namespace = None
    scope = None
    topic = None
    mode = "merge"
    content = None
    fmt_hint = ""
    filename = ""

    if "multipart/form-data" in content_type:
        try:
            from api.upload import parse_multipart
            content_length = int(handler.headers.get("Content-Length", 0))
            fields, files = parse_multipart(handler.rfile, content_type, content_length)
        except Exception as exc:
            return bad(handler, f"multipart parse failed: {exc}", 400) and True

        def _field(name, default=""):
            v = fields.get(name)
            if isinstance(v, bytes):
                return v.decode("utf-8", "replace")
            return v if v is not None else default

        namespace = _field("namespace", "schema-kg")
        scope = _field("scope", "")
        topic = _field("sub_scope") or _field("topic") or None
        mode = _field("mode", "merge") or "merge"
        fmt_hint = _field("format", "")
        # 取 file 字段（或第一个文件）
        if files:
            if "file" in files:
                filename, file_data = files["file"]
            else:
                filename, file_data = next(iter(files.values()))
            content = file_data.decode("utf-8", "replace") if isinstance(file_data, (bytes, bytearray)) else str(file_data)
    else:
        # JSON 模式（兼容 v1）
        body = read_body(handler)
        logger.info("_handle_import JSON mode: body type=%s, body=%s", type(body).__name__, str(body)[:200])
        namespace = body.get("namespace", "schema-kg")
        scope = body.get("scope", "")
        topic = body.get("topic") or body.get("sub_scope")
        mode = body.get("mode", "merge") or "merge"
        fmt_hint = body.get("format", "turtle")
        content_val = body.get("content", "")
        logger.info("_handle_import content type=%s, value=%s", type(content_val).__name__, str(content_val)[:100])
        content = content_val.strip() if isinstance(content_val, str) else ""

    if not namespace:
        namespace = "schema-kg"
    err = _validate_namespace(namespace)
    if err:
        return bad(handler, err, 400) and True
    # v2: scope 与写保护
    # 如果表单中传递了 scope，则使用表单中的值
    if not scope:
        scope = resolve_scope_ontology(handler, parsed)
    if _check_write_allowed(handler, scope, namespace):
        return True

    if not content:
        return bad(handler, "content (or file) is required", 400) and True
    if mode not in ("merge", "replace"):
        return bad(handler, f"invalid mode '{mode}'; expected merge|replace", 400) and True

    store = _get_store()
    graph_uri = _get_graph_uri(namespace, scope, topic)

    # 解析 RDF 内容
    from rdflib import Graph, URIRef
    rdf_fmt = _guess_rdf_format(filename, fmt_hint)
    g = Graph()
    try:
        g.parse(data=content, format=rdf_fmt)
    except Exception as exc:
        return bad(handler, f"RDF parse failed (format={rdf_fmt}): {exc}", 400) and True

    # replace 模式：先清空目标图
    if mode == "replace":
        _sparql_update(store, f"DROP SILENT GRAPH <{graph_uri}>")

    # 将三元组插入到命名图（按 BNode/Literal/URIRef 区分对象序列化）
    skipped = 0
    triple_strs = []
    for s, p, o in g:
        try:
            from rdflib import BNode
            s_str = f"<{s}>" if not isinstance(s, BNode) else f"_:{s}"
            p_str = f"<{p}>"
            if isinstance(o, URIRef):
                o_str = f"<{o}>"
            elif isinstance(o, BNode):
                o_str = f"_:{o}"
            else:
                # Literal：带类型/语言
                lit = str(o)
                lang = getattr(o, "language", None)
                dtype = getattr(o, "datatype", None)
                if lang:
                    o_str = f'"{_sparql_escape(lit)}"@{lang}'
                elif dtype:
                    o_str = f'"{_sparql_escape(lit)}"^^<{dtype}>'
                else:
                    o_str = f'"{_sparql_escape(lit)}"'
            triple_strs.append(f"{s_str} {p_str} {o_str} .")
        except Exception:
            skipped += 1
            continue

    if triple_strs:
        # 分批 INSERT（避免单次 SPARQL 过长，每批 500 三元组）
        BATCH = 500
        for i in range(0, len(triple_strs), BATCH):
            batch = " ".join(triple_strs[i:i + BATCH])
            insert_q = f"INSERT DATA {{ GRAPH <{graph_uri}> {{ {batch} }} }}"
            _sparql_update(store, insert_q)

    j(handler, {
        "ok": True,
        "imported": len(triple_strs),
        "skipped": skipped,
        "errors": [],
        "target_graph": graph_uri,
        "format": rdf_fmt,
        "mode": mode,
    })
    return True


def _handle_export(handler, parsed) -> bool:
    """v2: 支持两种模式：
    - ?uri=<graph_uri>：直接按命名图 URI 导出（用于 /graphs 列表中的下载）
    - ?namespace=&scope=&topic=：按 namespace/scope/topic 组装 graph_uri（v1 兼容）

    ?download=1 时返回 Content-Disposition: attachment（浏览器触发下载）
    """
    if _require_kg_ready(handler):
        return True
    qs = parse_qs(parsed.query or "")
    fmt = (qs.get("format", ["turtle"])[0] or "turtle").strip()
    download = (qs.get("download", ["0"])[0] or "0").strip() in ("1", "true", "yes")

    graph_uri = (qs.get("uri", [""])[0] or "").strip()
    if graph_uri:
        # v2: 直接用 URI；解析回 namespace/scope/topic 用于校验
        try:
            mods = _load_kg_modules()
            namespace, scope, _sub = mods["scope"].parse_uri(graph_uri)
        except Exception as exc:
            return bad(handler, f"invalid graph uri: {exc}", 400) and True
        err = _validate_namespace(namespace)
        if err:
            return bad(handler, err, 400) and True
    else:
        # v1 兼容：从 namespace/scope/topic 组装
        namespace = (qs.get("namespace", ["schema-kg"])[0] or "schema-kg").strip()
        err = _validate_namespace(namespace)
        if err:
            return bad(handler, err, 400) and True
        scope = (qs.get("scope", ["global"])[0] or "global").strip()
        topic = (qs.get("topic", [""])[0] or "").strip() or None
        graph_uri = _get_graph_uri(namespace, scope, topic)

    store = _get_store()
    rdf_format = _RDF_FORMAT_MAP.get(fmt.lower(), "turtle")
    
    from rdflib import Graph, URIRef, Literal
    from rdflib.namespace import RDF, RDFS, OWL
    
    query = f"""
        SELECT ?s ?p ?o ?o_type
        WHERE {{
            GRAPH <{graph_uri}> {{
                ?s ?p ?o .
                BIND(IF(isURI(?o), 'uri', IF(isLiteral(?o), 'literal', 'blank')) AS ?o_type)
            }}
        }}
    """
    rows = _sparql_select_graph(store, graph_uri, query)
    
    g = Graph()
    for row in rows:
        data_row = row.get("data", row)
        s = URIRef(data_row.get("s"))
        p = URIRef(data_row.get("p"))
        o_val = data_row.get("o")
        
        if o_val and (o_val.startswith("http://") or o_val.startswith("https://")):
            o = URIRef(o_val)
        else:
            o = Literal(o_val)
        
        g.add((s, p, o))
    
    data = g.serialize(format=rdf_format)
    if isinstance(data, str):
        data_bytes = data.encode("utf-8")
    else:
        data_bytes = data

    # 下载模式：返回原始 RDF 字节流，带 Content-Disposition
    if download:
        ext = {"turtle": "ttl", "xml": "owl", "nt": "nt", "json-ld": "jsonld"}.get(rdf_format, "ttl")
        filename = f"ontology-{namespace}-{int(time.time())}.{ext}"
        handler.send_response(200)
        handler.send_header("Content-Type", f"application/{rdf_format}; charset=utf-8"
                            if rdf_format != "xml" else "application/rdf+xml; charset=utf-8")
        handler.send_header("Content-Length", str(len(data_bytes)))
        handler.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        handler.send_header("Cache-Control", "no-store")
        handler.send_header("X-Content-Type-Options", "nosniff")
        handler.send_header("X-Frame-Options", "DENY")
        handler.send_header("Referrer-Policy", "strict-origin-when-cross-origin")
        handler.end_headers()
        handler.wfile.write(data_bytes)
        return True

    # 默认：JSON 包装
    j(handler, {
        "ok": True,
        "format": rdf_format,
        "data": data_bytes.decode("utf-8") if isinstance(data_bytes, (bytes, bytearray)) else data_bytes,
        "triples": len(g),
        "graph_uri": graph_uri,
    })
    return True


# ── Reasoning（推理） ─────────────────────────────────────────────────────────

def _handle_reason(handler, parsed) -> bool:
    """POST /api/ontology/reason

    执行 OWL RL 推理，返回推理结果：
    - 分类结果（类层次结构）
    - 类型推断（个体的推断类型）
    - 一致性检查（检测不一致性）

    请求体：{scope, namespace, topic}
    返回：{ok, consistent, statistics, classification, inferences, inconsistencies}
    """
    if _require_kg_ready(handler):
        return True
    body = read_body(handler)
    scope = resolve_scope_ontology(handler, parsed)
    namespace = body.get("namespace", "schema-kg")
    topic = body.get("topic")

    store = _get_store()
    graph_uri = _get_graph_uri(namespace, scope, topic)

    from rdflib import Graph, URIRef, Literal
    from rdflib.namespace import RDF, RDFS, OWL
    try:
        import owlrl
    except ImportError:
        return bad(handler, "OWL RL reasoning is not available: owlrl package is not installed", 503) and True

    try:
        rdflib_store = store._get_store()
        g = Graph()
        if hasattr(rdflib_store, 'query') and not hasattr(rdflib_store, 'endpoint'):
            query_graph = f'SELECT ?s ?p ?o WHERE {{ GRAPH <{graph_uri}> {{ ?s ?p ?o }} }}'
            qres = rdflib_store.query(query_graph)
            rows = list(qres)
            for row in rows:
                s, p, o = row
                g.add((s, p, o))
        else:
            for triple in rdflib_store:
                g.add(triple)

        initial_count = len(g)
        owlrl.DeductiveClosure(owlrl.OWLRL_Semantics).expand(g)
        new_triples_count = len(g) - initial_count

        class_hierarchy = {}
        for s, p, o in g:
            if p == RDFS.subClassOf and str(s).startswith("http://intellect.local/") and str(o).startswith("http://intellect.local/"):
                s_name = str(s).split("/")[-1] if "/" in str(s) else str(s)
                o_name = str(o).split("/")[-1] if "/" in str(o) else str(o)
                if s_name not in class_hierarchy:
                    class_hierarchy[s_name] = []
                if o_name != s_name and o_name not in class_hierarchy[s_name]:
                    class_hierarchy[s_name].append(o_name)

        type_inferences = {}
        for s, p, o in g:
            if p == RDF.type and str(s).startswith("http://intellect.local/") and str(o).startswith("http://intellect.local/"):
                ind_name = str(s).split("/")[-1] if "/" in str(s) else str(s)
                type_name = str(o).split("/")[-1] if "/" in str(o) else str(o)
                if ind_name not in type_inferences:
                    type_inferences[ind_name] = []
                if type_name not in type_inferences[ind_name]:
                    type_inferences[ind_name].append(type_name)

        inconsistencies = []
        disjoint_pairs = set()
        for s, p, o in g:
            if p == OWL.disjointWith:
                pair = tuple(sorted([str(s), str(o)]))
                disjoint_pairs.add(pair)

        for pair in disjoint_pairs:
            cls1, cls2 = pair
            common_individuals = []
            for s1, p1, o1 in g:
                if p1 == RDF.type and o1 == URIRef(cls1):
                    for s2, p2, o2 in g:
                        if s2 == s1 and p2 == RDF.type and o2 == URIRef(cls2):
                            common_individuals.append(str(s1))
            if common_individuals:
                inconsistencies.append({
                    "type": "disjoint_classes_violation",
                    "severity": "ERROR",
                    "message": f"以下个体同时是不相交类 {cls1.split('/')[-1]} 和 {cls2.split('/')[-1]} 的实例",
                    "individuals": common_individuals
                })
    except Exception as e:
        import traceback
        logger.exception("OWL RL reasoning failed: %s", e)
        return bad(handler, f"OWL RL reasoning error: {str(e)}", 500) and True

    j(handler, {
        "ok": True,
        "consistent": len(inconsistencies) == 0,
        "statistics": {
            "original_triples": initial_count,
            "inferred_triples": len(g),
            "new_triples": new_triples_count
        },
        "classification": {
            "class_hierarchy": class_hierarchy
        },
        "inferences": {
            "type_inferences": type_inferences
        },
        "inconsistencies": inconsistencies
    })
    return True


# ── Graphs 管理（v2 新增） ───────────────────────────────────────────────────

def _handle_list_graphs(handler, parsed) -> bool:
    """GET /api/ontology/graphs?scope={scope}

    列出指定 scope 下所有命名图及 triple 计数。

    实现：通过 SPARQL 查询所有以 ``{KG_BASE}/{scope}/`` 开头的 graph URI，
    再用 scope.py 的 parse_uri 解析回 namespace/sub_scope。
    """
    if _require_kg_ready(handler):
        return True
    qs = parse_qs(parsed.query or "")
    # scope 默认走 resolve_scope_ontology（与读路径一致）
    explicit_scope = (qs.get("scope", [""])[0] or "").strip()
    if explicit_scope:
        try:
            from api.plugins_manage import _is_admin
            if _is_admin(handler):
                scope = explicit_scope
            else:
                own = _auto_resolve_scope(handler, _EMPTY_PARSED)
                if own == "global":
                    scope = explicit_scope
                elif explicit_scope == own:
                    scope = explicit_scope
                else:
                    scopes = _list_scopes(handler)
                    if explicit_scope in scopes:
                        scope = explicit_scope
                    else:
                        j(handler, {"error": "scope mismatch: cannot list other user's graphs"}, status=403)
                        return True
        except Exception:
            logger.debug("admin check failed in _handle_list_graphs", exc_info=True)
            scope = explicit_scope
    else:
        scope = resolve_scope_ontology(handler, parsed)

    store = _get_store()
    mods = _load_kg_modules()
    scope_mod = mods["scope"]
    KG_BASE = scope_mod.KG_BASE

    sparql = (
        "SELECT ?g (COUNT(*) AS ?cnt) WHERE {"
        " GRAPH ?g { ?s ?p ?o } "
        f" FILTER(STRSTARTS(STR(?g), \"{_sparql_escape(KG_BASE)}/{_sparql_escape(scope)}/\")) "
        "} GROUP BY ?g ORDER BY ?g"
    )
    rows = _sparql_select_graph(store, "", sparql)

    graphs = []
    for r in rows:
        data = r.get("data", {})
        g_uri = data.get("g")
        cnt = data.get("cnt", "0")
        try:
            cnt_int = int(cnt)
        except (TypeError, ValueError):
            cnt_int = 0
        if not g_uri:
            continue
        # 解析回 namespace/sub_scope
        try:
            ns, _sc, sub = scope_mod.parse_uri(g_uri)
        except Exception:
            continue  # 非 KG 命名空间的图跳过
        # 只保留合法 namespace
        if ns not in VALID_NAMESPACES:
            continue
        graphs.append({
            "uri": g_uri,
            "namespace": ns,
            "sub_scope": sub,
            "triples": cnt_int,
        })

    j(handler, {"scope": scope, "graphs": graphs})
    return True


def _handle_create_graph(handler, parsed) -> bool:
    """POST /api/ontology/graphs

    Body: {namespace, sub_scope?, template: "empty"|"basic_owl", scope?}

    新建命名图：写入一条占位三元组（template=basic_owl 时插入 owl:Ontology 声明），
    确保 /graphs 列表能看到它。empty 模板仅创建图（插入并立即删除占位）。
    """
    if _require_kg_ready(handler):
        return True
    body = read_body(handler)
    namespace = body.get("namespace", "schema-kg")
    err = _validate_namespace(namespace)
    if err:
        return bad(handler, err, 400) and True
    # schema-kg / document-kg 支持 sub_scope；其他忽略 sub_scope
    sub_scope = body.get("sub_scope") or body.get("topic")
    if sub_scope and namespace not in ("schema-kg", "document-kg"):
        return bad(handler, f"namespace '{namespace}' does not support sub_scope", 400) and True
    # v2: scope 与写保护，优先从请求体中读取 scope
    body_scope = body.get("scope", "").strip()
    if body_scope:
        scope = body_scope
    else:
        scope = resolve_scope_ontology(handler, parsed)
    if _check_write_allowed(handler, scope, namespace):
        return True

    template = (body.get("template") or "empty").strip()
    if template not in ("empty", "basic_owl"):
        return bad(handler, f"invalid template '{template}'; expected empty|basic_owl", 400) and True

    store = _get_store()
    graph_uri = _get_graph_uri(namespace, scope, sub_scope)

    if template == "basic_owl":
        from rdflib import Graph, URIRef, Literal
        from rdflib.namespace import RDF, RDFS, OWL
        g = Graph()
        ont = URIRef(graph_uri)
        g.add((ont, RDF.type, OWL.Ontology))
        g.add((ont, RDFS.label, Literal(f"{namespace} ontology")))
        
        base_uri = graph_uri.rstrip('/') + '/'
        
        thing_uri = URIRef(base_uri + "Thing")
        g.add((thing_uri, RDF.type, OWL.Class))
        g.add((thing_uri, RDFS.label, Literal("Thing")))
        g.add((thing_uri, RDFS.comment, Literal("The root class of all classes")))
        
        person_uri = URIRef(base_uri + "Person")
        g.add((person_uri, RDF.type, OWL.Class))
        g.add((person_uri, RDFS.label, Literal("Person")))
        g.add((person_uri, RDFS.comment, Literal("A human being")))
        g.add((person_uri, RDFS.subClassOf, thing_uri))
        
        has_name_uri = URIRef(base_uri + "hasName")
        g.add((has_name_uri, RDF.type, OWL.DatatypeProperty))
        g.add((has_name_uri, RDFS.label, Literal("hasName")))
        g.add((has_name_uri, RDFS.comment, Literal("The name of a person")))
        g.add((has_name_uri, RDFS.domain, person_uri))
        
        has_father_uri = URIRef(base_uri + "hasFather")
        g.add((has_father_uri, RDF.type, OWL.ObjectProperty))
        g.add((has_father_uri, RDFS.label, Literal("hasFather")))
        g.add((has_father_uri, RDFS.comment, Literal("The father relationship")))
        g.add((has_father_uri, RDFS.domain, person_uri))
        g.add((has_father_uri, RDFS.range, person_uri))
        
        def _rdf_term(o):
            if isinstance(o, URIRef):
                return f"<{o}>"
            return '"' + _sparql_escape(str(o)) + '"'

        triples = " ".join(
            f"<{s}> <{p}> {_rdf_term(o)} ."
            for s, p, o in g
        )
        if triples:
            _sparql_update(store, f"INSERT DATA {{ GRAPH <{graph_uri}> {{ {triples} }} }}")
    else:
        # empty: 插入一条系统元数据三元组作为占位，确保 /graphs 列表能看到此图。
        # 不删除占位（否则 GraphDB 中空图不出现在列表里）。
        placeholder = f"<{graph_uri}> <http://www.w3.org/1999/02/22-rdf-syntax-ns#type> <http://intellect.local/kg/EmptyGraphMarker> ."
        _sparql_update(store, f"INSERT DATA {{ GRAPH <{graph_uri}> {{ {placeholder} }} }}")

    j(handler, {"ok": True, "uri": graph_uri, "namespace": namespace, "sub_scope": sub_scope, "template": template})
    return True


def _handle_delete_graph(handler, parsed) -> bool:
    """DELETE /api/ontology/graphs?uri={uri}

    删除命名图。规则：
    - global scope 下任何图都不可删（系统级）
    - skills-kg 不可删
    - 非 global：调用者只能删自身 scope 的图（管理员可删任意非 global 图）
    """
    if _require_kg_ready(handler):
        return True
    qs = parse_qs(parsed.query or "")
    graph_uri = (qs.get("uri", [""])[0] or "").strip()
    if not graph_uri:
        return bad(handler, "uri is required", 400) and True
    if _validate_uri_or_bad(handler, graph_uri, "uri"):
        return True

    # 解析 graph_uri 回 namespace/scope/sub_scope
    try:
        mods = _load_kg_modules()
        namespace, scope, sub = mods["scope"].parse_uri(graph_uri)
    except Exception as exc:
        return bad(handler, f"invalid graph uri: {exc}", 400) and True
    err = _validate_namespace(namespace)
    if err:
        return bad(handler, err, 400) and True

    # skills-kg 不可删
    if namespace == "skills-kg":
        j(handler, {"error": "skills-kg is system-level; cannot be deleted"}, status=403)
        return True
    # global scope 不可删
    if scope == "global":
        j(handler, {"error": "global scope is system-level; cannot be deleted"}, status=403)
        return True
    # scope 一致性：非管理员只能删自身 scope
    try:
        from api.plugins_manage import _is_admin
        if not _is_admin(handler):
            own_scope = _auto_resolve_scope(handler, _EMPTY_PARSED)
            if scope != own_scope:
                j(handler, {"error": f"scope mismatch: caller owns '{own_scope}' but tried to delete graph in '{scope}'"}, status=403)
                return True
    except Exception:
        logger.debug("admin check failed in _handle_delete_graph", exc_info=True)

    store = _get_store()
    _sparql_update(store, f"DROP SILENT GRAPH <{graph_uri}>")
    j(handler, {"ok": True, "deleted": graph_uri, "namespace": namespace, "scope": scope, "sub_scope": sub})
    return True


# ── Annotations / 评论（v2 新增，与 WebProtégé 对齐） ───────────────────────

# OA / DC / SKOS 命名空间常量
_OA = "http://www.w3.org/ns/oa#"
_DC = "http://purl.org/dc/terms/"
_SKOS = "http://www.w3.org/2004/02/skos/core#"

# 标准的 rdfs:label / rdfs:comment 作为内嵌 annotation（不单独存储）
_EMBEDDED_ANN_PREDICATES = {
    "http://www.w3.org/2000/01/rdf-schema#label": "label",
    "http://www.w3.org/2000/01/rdf-schema#comment": "comment",
    f"{_SKOS}definition": "skos:definition",
    f"{_DC}creator": "dc:creator",
    f"{_DC}created": "dc:created",
}


def _handle_get_annotations(handler, parsed) -> bool:
    """GET /api/ontology/annotations?uri={entity_uri}&scope={scope}

    返回实体的所有 annotation：
    - 内嵌 annotation（rdfs:label, rdfs:comment, skos:definition, dc:creator, dc:created）
    - OA 评论（oa:Annotation，hasTarget=entity_uri，hasBody=评论文本）

    跨所有命名图查询（实体可能被多个 graph 引用）。
    """
    if _require_kg_ready(handler):
        return True
    qs = parse_qs(parsed.query or "")
    entity_uri = (qs.get("uri", [""])[0] or "").strip()
    if not entity_uri:
        return bad(handler, "uri is required", 400) and True
    if _validate_uri_or_bad(handler, entity_uri, "uri"):
        return True

    store = _get_store()

    # 1) 查询内嵌 annotation（跨所有 graph）
    annotations = []
    for pred, name in _EMBEDDED_ANN_PREDICATES.items():
        sparql = (
            "SELECT ?val ?g WHERE { "
            f" GRAPH ?g {{ <{entity_uri}> <{pred}> ?val }} "
            "} ORDER BY ?g"
        )
        rows = _sparql_select_graph(store, "", sparql)
        for r in rows:
            data = r.get("data", {})
            val = data.get("val")
            g = data.get("g")
            if val is None:
                continue
            annotations.append({
                "type": "embedded",
                "predicate": pred,
                "name": name,
                "value": val,
                "graph": g,
            })

    # 2) 查询 OA 评论
    sparql = (
        "SELECT ?anno ?body ?creator ?created ?g WHERE { "
        f" GRAPH ?g {{ "
        f"  ?anno <{_OA}hasTarget> <{entity_uri}> ;"
        f"        <{_OA}hasBody> ?body ."
        f"  OPTIONAL {{ ?anno <{_DC}creator> ?creator }} "
        f"  OPTIONAL {{ ?anno <{_DC}created> ?created }} "
        " } "
        "} ORDER BY DESC(?created)"
    )
    rows = _sparql_select_graph(store, "", sparql)
    for r in rows:
        data = r.get("data", {})
        anno_uri = data.get("anno")
        if not anno_uri:
            continue
        annotations.append({
            "type": "comment",
            "anno_uri": anno_uri,
            "body": data.get("body", ""),
            "creator": data.get("creator"),
            "created": data.get("created"),
            "graph": data.get("g"),
        })

    j(handler, {"entity_uri": entity_uri, "annotations": annotations, "count": len(annotations)})
    return True


def _handle_upsert_annotation(handler, parsed) -> bool:
    """POST /api/ontology/annotations

    Body 分两种：
    - 内嵌 annotation：{entity_uri, predicate, value, namespace, scope?, sub_scope?}
        predicate 必须是 _EMBEDDED_ANN_PREDICATES 中的键（避免任意谓词注入）
    - 评论：{entity_uri, body, creator?, namespace, scope?, sub_scope?}
        会创建一个新的 oa:Annotation 实例

    scope 走 resolve_scope_ontology；写保护同其他端点。
    """
    if _require_kg_ready(handler):
        return True
    body = read_body(handler)
    namespace = body.get("namespace", "schema-kg")
    err = _validate_namespace(namespace)
    if err:
        return bad(handler, err, 400) and True
    scope = resolve_scope_ontology(handler, parsed)
    if _check_write_allowed(handler, scope, namespace):
        return True

    entity_uri = (body.get("entity_uri") or "").strip()
    if not entity_uri:
        return bad(handler, "entity_uri is required", 400) and True
    if _validate_uri_or_bad(handler, entity_uri, "entity_uri"):
        return True

    sub_scope = body.get("sub_scope") or body.get("topic")
    store = _get_store()
    graph_uri = _get_graph_uri(namespace, scope, sub_scope)

    # 分支：评论 vs 内嵌 annotation
    if "body" in body and not body.get("predicate"):
        # 评论
        comment_body = (body.get("body") or "").strip()
        if not comment_body:
            return bad(handler, "body is required for comment", 400) and True
        creator = (body.get("creator") or "").strip()
        created = (body.get("created") or "").strip()
        if not created:
            from datetime import datetime, timezone
            created = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

        anno_uri = f"http://intellect.local/kg/oa/anno-{uuid.uuid4().hex[:16]}"
        triples = [
            f"<{anno_uri}> <http://www.w3.org/1999/02/22-rdf-syntax-ns#type> <{_OA}Annotation> .",
            f"<{anno_uri}> <{_OA}hasTarget> <{entity_uri}> .",
            f'<{anno_uri}> <{_OA}hasBody> "{_sparql_escape(comment_body)}" .',
            f'<{anno_uri}> <{_DC}created> "{_sparql_escape(created)}"^^<http://www.w3.org/2001/XMLSchema#dateTime> .',
        ]
        if creator:
            triples.append(f'<{anno_uri}> <{_DC}creator> "{_sparql_escape(creator)}" .')
        insert_q = f"INSERT DATA {{ GRAPH <{graph_uri}> {{ {' '.join(triples)} }} }}"
        _sparql_update(store, insert_q)
        j(handler, {"ok": True, "anno_uri": anno_uri, "type": "comment", "graph": graph_uri})
        return True

    # 内嵌 annotation
    predicate = (body.get("predicate") or "").strip()
    if predicate not in _EMBEDDED_ANN_PREDICATES:
        return bad(handler, f"invalid predicate '{predicate}'; allowed: {sorted(_EMBEDDED_ANN_PREDICATES.keys())}", 400) and True
    value = (body.get("value") or "").strip()
    if not value:
        return bad(handler, "value is required", 400) and True

    # 删除旧的（同谓词），再插入新的
    _sparql_update(store, f"DELETE WHERE {{ GRAPH <{graph_uri}> {{ <{entity_uri}> <{predicate}> ?o }} }}")
    # dc:created 是 dateTime 类型
    if predicate == f"{_DC}created":
        obj = f'"{_sparql_escape(value)}"^^<http://www.w3.org/2001/XMLSchema#dateTime>'
    else:
        obj = f'"{_sparql_escape(value)}"'
    insert_q = f"INSERT DATA {{ GRAPH <{graph_uri}> {{ <{entity_uri}> <{predicate}> {obj} . }} }}"
    _sparql_update(store, insert_q)
    j(handler, {"ok": True, "entity_uri": entity_uri, "predicate": predicate, "value": value, "graph": graph_uri})
    return True


def _handle_delete_annotation(handler, parsed) -> bool:
    """DELETE /api/ontology/annotations?anno_uri={anno_uri}

    删除指定的 OA 评论。内嵌 annotation 不允许通过此端点删除
    （请用对应的 class/property/individual upsert 接口覆盖）。
    """
    if _require_kg_ready(handler):
        return True
    qs = parse_qs(parsed.query or "")
    anno_uri = (qs.get("anno_uri", [""])[0] or "").strip()
    if not anno_uri:
        return bad(handler, "anno_uri is required", 400) and True
    if _validate_uri_or_bad(handler, anno_uri, "anno_uri"):
        return True

    # 先查 anno 所在的 graph 和 target，确认存在
    store = _get_store()
    sparql = (
        "SELECT ?g WHERE { "
        f" GRAPH ?g {{ <{anno_uri}> <{_OA}hasTarget> ?t ; <{_OA}hasBody> ?b }} "
        "} LIMIT 1"
    )
    rows = _sparql_select_graph(store, "", sparql)
    if not rows:
        j(handler, {"error": "annotation not found or not a comment"}, status=404)
        return True
    g_uri = rows[0].get("data", {}).get("g")
    if not g_uri:
        j(handler, {"error": "could not resolve annotation graph"}, status=500)
        return True

    # 校验写权限：解析 graph_uri 的 scope/namespace，调用 _check_write_allowed
    try:
        mods = _load_kg_modules()
        ns, scope, _sub = mods["scope"].parse_uri(g_uri)
    except Exception as exc:
        return bad(handler, f"invalid graph uri in annotation: {exc}", 400) and True
    if _check_write_allowed(handler, scope, ns):
        return True

    # 只删 anno_uri 相关三元组（不要 DROP 整个图）
    _sparql_update(store, f"DELETE WHERE {{ GRAPH <{g_uri}> {{ <{anno_uri}> ?p ?o }} }}")
    j(handler, {"ok": True, "deleted": anno_uri, "graph": g_uri})
    return True


# ── 查询持久化 ────────────────────────────────────────────────────────────────

def _queries_dir() -> Path:
    """已保存的 SPARQL 查询存储目录。"""
    home = os.environ.get("INTELLECT_HOME", str(Path.home() / ".intellect"))
    d = Path(home) / "ontology" / "queries"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _handle_get_queries(handler, parsed) -> bool:
    # 查询持久化不依赖 KG 插件（用户可能在 KG 禁用时查看已保存的查询）
    qs = parse_qs(parsed.query or "")
    scope = (qs.get("scope", ["global"])[0] or "global").strip()
    d = _queries_dir()
    queries = []
    for f in d.glob("*.json"):
        try:
            with open(f, encoding="utf-8") as fh:
                q = json.load(fh)
            if q.get("scope") == scope:
                queries.append(q)
        except Exception:
            continue
    j(handler, {"queries": queries})
    return True


def _handle_save_query(handler) -> bool:
    body = read_body(handler)
    scope = body.get("scope", "global")
    name = body.get("name", "").strip()
    query = body.get("query", "").strip()
    namespace = body.get("namespace", "schema-kg")

    if not name or not query:
        return bad(handler, "name and query are required", 400) and True

    qid = body.get("id") or uuid.uuid4().hex[:12]
    err = _validate_qid(qid)
    if err:
        return bad(handler, err, 400) and True
    qobj = {"id": qid, "name": name, "query": query, "namespace": namespace, "scope": scope}
    d = _queries_dir()
    with open(d / f"{qid}.json", "w", encoding="utf-8") as fh:
        json.dump(qobj, fh, ensure_ascii=False, indent=2)
    j(handler, {"ok": True, "id": qid})
    return True


def _handle_delete_query(handler, parsed) -> bool:
    qid = parsed.path.rsplit("/", 1)[-1]
    err = _validate_qid(qid)
    if err:
        return bad(handler, err, 400) and True
    d = _queries_dir()
    f = d / f"{qid}.json"
    if f.exists():
        f.unlink()
    j(handler, {"ok": True, "deleted": qid})
    return True


# ── v3: 输入验证增强 ──────────────────────────────────────────────────────────

# localName 模式（用于子节点添加时只填 localName 的场景）
_LOCALNAME_RE = re.compile(r'^[A-Za-z][A-Za-z0-9_-]*$')

# 完整 URI 模式
_FULL_URI_RE = re.compile(r'^https?://[^\s<>]+$')

# label 长度上限
_LABEL_MAX = 200
_COMMENT_MAX = 2000


def _validate_label(label: str) -> Optional[str]:
    """校验 label 非空且长度合法。返回错误消息或 None。"""
    if not label or not label.strip():
        return "label is required"
    if len(label) > _LABEL_MAX:
        return f"label too long (max {_LABEL_MAX} chars)"
    return None


def _validate_uri_strict(uri: str, required: bool = True) -> Optional[str]:
    """校验 URI：完整 URI 或 localName。返回错误消息或 None。

    - required=True 时 uri 不能为空
    - 完整 URI：必须 http(s):// 开头
    - localName：必须 ^[A-Za-z][A-Za-z0-9_-]*$
    """
    if not uri or not uri.strip():
        return "uri is required" if required else None
    uri = uri.strip()
    if _FULL_URI_RE.match(uri):
        return None
    if _LOCALNAME_RE.match(uri):
        return None
    return f"invalid uri (must be http(s)://... or localName [A-Za-z][A-Za-z0-9_-]*): {uri[:80]}"


def _validate_predicate(pred: str) -> Optional[str]:
    """校验 annotation predicate：已知前缀或合法 URI。"""
    if not pred or not pred.strip():
        return "predicate is required"
    pred = pred.strip()
    # 已知前缀缩写
    known_prefixes = ("rdfs:", "skos:", "dc:", "owl:", "rdf:", "xsd:")
    if any(pred.startswith(p) for p in known_prefixes):
        return None
    # 完整 URI
    if _FULL_URI_RE.match(pred):
        return None
    return f"invalid predicate (use known prefix like rdfs:/skos:/dc: or full URI): {pred[:80]}"


def _build_full_uri(uri_or_local: str, scope: str, namespace: str, topic: Optional[str] = None) -> str:
    """如果输入是 localName，按命名规范拼接完整 URI；否则原样返回。"""
    uri_or_local = (uri_or_local or "").strip()
    if not uri_or_local:
        return ""
    if _FULL_URI_RE.match(uri_or_local):
        return uri_or_local
    # 拼接：http://intellect.local/kg/{scope}/{namespace}/[topic/]{localName}
    base = f"http://intellect.local/kg/{scope}/{namespace}/"
    if topic:
        base += f"{topic}/"
    return base + uri_or_local


def _compute_naming_prefix(scope: str, namespace: str, topic: Optional[str] = None) -> str:
    """计算资源命名规范前缀（用于前端副标题展示）。"""
    base = f"http://intellect.local/kg/{scope}/{namespace}/"
    if topic:
        base += f"{topic}/"
    return base


# ── v3: Comments 端点（独立于 annotations，语义更清晰） ─────────────────────

def _handle_get_comments(handler, parsed) -> bool:
    """GET /api/ontology/comments?uri={entity_uri}

    返回实体的所有评论（oa:Annotation，hasTarget=entity_uri）。
    跨所有命名图查询。
    """
    if _require_kg_ready(handler):
        return True
    qs = parse_qs(parsed.query or "")
    entity_uri = (qs.get("uri", [""])[0] or "").strip()
    if not entity_uri:
        return bad(handler, "uri is required", 400) and True
    if _validate_uri_or_bad(handler, entity_uri, "uri"):
        return True

    store = _get_store()
    sparql = (
        "SELECT ?anno ?body ?creator ?created ?g WHERE { "
        f" GRAPH ?g {{ "
        f"  ?anno <{_OA}hasTarget> <{entity_uri}> ;"
        f"        <{_OA}hasBody> ?body ."
        f"  OPTIONAL {{ ?anno <{_DC}creator> ?creator }} "
        f"  OPTIONAL {{ ?anno <{_DC}created> ?created }} "
        " } "
        "} ORDER BY DESC(?created)"
    )
    rows = _sparql_select_graph(store, "", sparql)
    comments = []
    for r in rows:
        data = r.get("data", {})
        anno_uri = data.get("anno")
        if not anno_uri:
            continue
        comments.append({
            "anno_uri": anno_uri,
            "body": data.get("body", ""),
            "creator": data.get("creator"),
            "created": data.get("created"),
            "graph": data.get("g"),
        })
    j(handler, {"entity_uri": entity_uri, "comments": comments, "count": len(comments)})
    return True


def _handle_upsert_comment(handler, parsed) -> bool:
    """POST /api/ontology/comments

    Body: {entity_uri, body, creator?, namespace, scope?, sub_scope?}
    创建一个新的 oa:Annotation 评论实例。
    """
    if _require_kg_ready(handler):
        return True
    body = read_body(handler)
    namespace = body.get("namespace", "schema-kg")
    err = _validate_namespace(namespace)
    if err:
        return bad(handler, err, 400) and True
    scope = resolve_scope_ontology(handler, parsed)
    if _check_write_allowed(handler, scope, namespace):
        return True

    entity_uri = (body.get("entity_uri") or "").strip()
    if not entity_uri:
        return bad(handler, "entity_uri is required", 400) and True
    if _validate_uri_or_bad(handler, entity_uri, "entity_uri"):
        return True

    comment_body = (body.get("body") or "").strip()
    if not comment_body:
        return bad(handler, "body is required", 400) and True
    if len(comment_body) > _COMMENT_MAX:
        return bad(handler, f"body too long (max {_COMMENT_MAX} chars)", 400) and True

    creator = (body.get("creator") or "").strip()
    created = (body.get("created") or "").strip()
    if not created:
        from datetime import datetime, timezone
        created = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    sub_scope = body.get("sub_scope") or body.get("topic")
    store = _get_store()
    graph_uri = _get_graph_uri(namespace, scope, sub_scope)

    anno_uri = f"http://intellect.local/kg/oa/anno-{uuid.uuid4().hex[:16]}"
    triples = [
        f"<{anno_uri}> <http://www.w3.org/1999/02/22-rdf-syntax-ns#type> <{_OA}Annotation> .",
        f"<{anno_uri}> <{_OA}hasTarget> <{entity_uri}> .",
        f'<{anno_uri}> <{_OA}hasBody> "{_sparql_escape(comment_body)}" .',
        f'<{anno_uri}> <{_DC}created> "{_sparql_escape(created)}"^^<http://www.w3.org/2001/XMLSchema#dateTime> .',
    ]
    if creator:
        triples.append(f'<{anno_uri}> <{_DC}creator> "{_sparql_escape(creator)}" .')
    insert_q = f"INSERT DATA {{ GRAPH <{graph_uri}> {{ {' '.join(triples)} }} }}"
    _sparql_update(store, insert_q)
    j(handler, {"ok": True, "anno_uri": anno_uri, "graph": graph_uri})
    return True


def _handle_delete_comment(handler, parsed) -> bool:
    """DELETE /api/ontology/comments/<anno_uri>?namespace=&scope=&topic="""
    if _require_kg_ready(handler):
        return True
    qs = parse_qs(parsed.query or "")
    namespace = (qs.get("namespace", ["schema-kg"])[0] or "schema-kg").strip()
    err = _validate_namespace(namespace)
    if err:
        return bad(handler, err, 400) and True
    scope = resolve_scope_ontology(handler, parsed)
    if _check_write_allowed(handler, scope, namespace):
        return True

    topic = (qs.get("topic", [""])[0] or "").strip() or None
    anno_uri = unquote(parsed.path.split("/api/ontology/comments/", 1)[1]) if "/api/ontology/comments/" in parsed.path else ""
    if _validate_uri_or_bad(handler, anno_uri, "anno_uri"):
        return True

    store = _get_store()
    graph_uri = _get_graph_uri(namespace, scope, topic)
    delete_q = f"""
    DELETE WHERE {{ GRAPH <{graph_uri}> {{ <{anno_uri}> ?p ?o }} }}
    """
    _sparql_update(store, delete_q)
    j(handler, {"ok": True, "deleted": anno_uri})
    return True


# ── v3: Graph Overview 端点 ─────────────────────────────────────────────────

def _handle_get_graph_overview(handler, parsed) -> bool:
    """GET /api/ontology/graph-overview?scope=&namespace=&topic=&limit=100

    返回当前命名图的全部节点与边（用于 Graph Overview 页面）。

    节点类型：
    - class: owl:Class / rdfs:Class
    - property: owl:ObjectProperty / DatatypeProperty / AnnotationProperty / rdf:Property
    - individual: 任何有 rdf:type 但不是 Class/Property 的资源
    - literal: 字面量值

    节点上限 limit（默认 100，最大 500）：按度数排序取前 N 个。

    返回:
    {
      "nodes": [{"uri", "label", "type", "comment", "degree"}, ...],
      "links": [{"source", "target", "predicate", "label"}, ...],
      "namespace", "scope", "total_triples", "limited": bool
    }
    """
    if _require_kg_ready(handler):
        return True
    qs = parse_qs(parsed.query or "")
    scope = resolve_scope_ontology(handler, parsed)
    namespace = (qs.get("namespace", ["schema-kg"])[0] or "schema-kg").strip()
    topic = (qs.get("topic", [""])[0] or "").strip() or None
    try:
        limit = int((qs.get("limit", ["100"])[0] or "100"))
    except ValueError:
        limit = 100
    limit = max(10, min(500, limit))

    err = _validate_namespace(namespace)
    if err:
        return bad(handler, err, 400) and True

    store = _get_store()
    graph_uri = _get_graph_uri(namespace, scope, topic)

    # 查询全部三元组（s p o），仅 URI 资源（过滤字面量 o，单独统计）
    # 一次 SELECT 拉全部，前端按 limit 截断
    sparql = (
        "SELECT ?s ?p ?o ?olabel ?slabel ?plabel WHERE { "
        f" GRAPH <{graph_uri}> {{ "
        "  ?s ?p ?o ."
        "  FILTER(isIRI(?s) && isIRI(?p))"
        "  OPTIONAL { ?s <http://www.w3.org/2000/01/rdf-schema#label> ?slabel }"
        "  OPTIONAL { ?p <http://www.w3.org/2000/01/rdf-schema#label> ?plabel }"
        "  OPTIONAL { ?o <http://www.w3.org/2000/01/rdf-schema#label> ?olabel }"
        " } "
        "} LIMIT 2000"
    )
    rows = _sparql_select_graph(store, graph_uri, sparql)

    # 节点收集（uri -> {label, type, comment, degree}）
    nodes_map: Dict[str, Dict[str, Any]] = {}
    links: List[Dict[str, Any]] = []
    # 类型映射：从主查询结果中提取 rdf:type 信息
    type_map: Dict[str, str] = {}

    RDF_TYPE = "http://www.w3.org/1999/02/22-rdf-syntax-ns#type"
    OWL_CLASS = "http://www.w3.org/2002/07/owl#Class"
    RDFS_CLASS = "http://www.w3.org/2000/01/rdf-schema#Class"
    OWL_OBJ = "http://www.w3.org/2002/07/owl#ObjectProperty"
    OWL_DT = "http://www.w3.org/2002/07/owl#DatatypeProperty"
    OWL_ANN = "http://www.w3.org/2002/07/owl#AnnotationProperty"
    RDF_PROP = "http://www.w3.org/1999/02/22-rdf-syntax-ns#Property"

    # 先从主查询 rows 中提取 rdf:type 信息构建 type_map
    for r in rows:
        data = r.get("data", {}) if isinstance(r, dict) else {}
        s_val = str(data.get("s") or "")
        p_val = str(data.get("p") or "")
        o_val = str(data.get("o") or "")
        if p_val == RDF_TYPE and s_val and o_val:
            if o_val in (OWL_CLASS, RDFS_CLASS):
                type_map[s_val] = "class"
            elif o_val == OWL_OBJ:
                type_map[s_val] = "object_property"
            elif o_val == OWL_DT:
                type_map[s_val] = "datatype_property"
            elif o_val == OWL_ANN:
                type_map[s_val] = "annotation_property"
            elif o_val == RDF_PROP:
                type_map[s_val] = "property"
            else:
                if s_val not in type_map:
                    type_map[s_val] = "individual"

    def _classify(uri: str) -> str:
        """根据已知 type 分类。"""
        uri_str = str(uri)
        t = type_map.get(uri_str)
        if t == "class":
            return "class"
        if t in ("object_property", "datatype_property", "annotation_property", "property"):
            return "property"
        if t == "individual":
            return "individual"
        return "other"

    def _ensure_node(uri: str, label: Optional[str] = None):
        if not uri:
            return
        if uri not in nodes_map:
            nodes_map[uri] = {
                "uri": uri,
                "label": label or "",
                "type": _classify(uri),
                "comment": "",
                "degree": 0,
                "parent": "",
            }
        elif label and not nodes_map[uri]["label"]:
            nodes_map[uri]["label"] = label

    def _short_pred(p: str) -> str:
        for pref, short in [
            ("http://www.w3.org/2000/01/rdf-schema#", "rdfs:"),
            ("http://www.w3.org/1999/02/22-rdf-syntax-ns#", "rdf:"),
            ("http://www.w3.org/2002/07/owl#", "owl:"),
            ("http://www.w3.org/2004/02/skos/core#", "skos:"),
            ("http://purl.org/dc/terms/", "dc:"),
        ]:
            if p.startswith(pref):
                return short + p[len(pref):]
        idx = max(p.rfind("#"), p.rfind("/"))
        return p[idx + 1:] if idx >= 0 else p

    for r in rows:
        data = r.get("data", {})
        s = data.get("s")
        p = data.get("p")
        o = data.get("o")
        if not s or not p:
            continue
        slabel = data.get("slabel") or ""
        plabel = data.get("plabel") or ""
        olabel = data.get("olabel") or ""

        _ensure_node(s, slabel)
        nodes_map[s]["degree"] += 1
        # p 也作为节点（可选，这里不作为节点，只作为边）
        if o and _FULL_URI_RE.match(o):
            _ensure_node(o, olabel)
            nodes_map[o]["degree"] += 1
            links.append({
                "source": s,
                "target": o,
                "predicate": p,
                "label": plabel or _short_pred(p),
            })
        # 字面量 o 不作为节点（避免节点爆炸）

    # 查询类的 parent（subClassOf）用于层次布局
    parent_sparql = (
        "SELECT ?child ?parent WHERE { "
        f" GRAPH <{graph_uri}> {{ "
        "  ?child <http://www.w3.org/2000/01/rdf-schema#subClassOf> ?parent ."
        "  FILTER(isIRI(?child) && isIRI(?parent))"
        " } } LIMIT 1000"
    )
    parent_rows = _sparql_select_graph(store, graph_uri, parent_sparql)
    for r in parent_rows:
        data = r.get("data", {})
        child = data.get("child")
        parent = data.get("parent")
        if child and parent and child in nodes_map:
            nodes_map[child]["parent"] = parent

    # 查询 comment 用于节点（可选，限制只查前 200 个节点的 comment）
    if nodes_map:
        node_uris = list(nodes_map.keys())[:200]
        for uri in node_uris:
            csparql = (
                "SELECT ?comment WHERE { "
                f" GRAPH <{graph_uri}> {{ "
                f"  <{uri}> <http://www.w3.org/2000/01/rdf-schema#comment> ?comment"
                " } } LIMIT 1"
            )
            crows = _sparql_select_graph(store, graph_uri, csparql)
            if crows:
                cmt = crows[0].get("data", {}).get("comment")
                if cmt:
                    nodes_map[uri]["comment"] = cmt

    # 在返回前用 type_map 重新更新所有节点的 type（修复 _ensure_node 时序问题）
    for uri, node in nodes_map.items():
        t = type_map.get(uri)
        if t == "class":
            node["type"] = "class"
        elif t in ("object_property", "datatype_property", "annotation_property", "property"):
            node["type"] = "property"
        elif t == "individual":
            node["type"] = "individual"

    # 按度数排序，截断 limit
    all_nodes = sorted(nodes_map.values(), key=lambda n: -n["degree"])
    limited = len(all_nodes) > limit
    kept = all_nodes[:limit]
    kept_uris = {n["uri"] for n in kept}
    kept_links = [l for l in links if l["source"] in kept_uris and l["target"] in kept_uris]

    j(handler, {
        "nodes": kept,
        "links": kept_links,
        "namespace": namespace,
        "scope": scope,
        "topic": topic,
        "total_nodes": len(all_nodes),
        "total_links": len(links),
        "limit": limit,
        "limited": limited,
        "naming_prefix": _compute_naming_prefix(scope, namespace, topic),
    })
    return True
