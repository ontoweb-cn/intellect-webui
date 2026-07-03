# 代码质量与安全评审报告 — PR #2 (feat/KG-integration)

**评审范围**：19 个变更文件，~10,320 行新增代码  
**评审日期**：2026-07-03  
**源分支**：`wustbd/intellect-webui` → `main`  
**合并提交**：`f52af1c`

---

## 🔴 安全问题（需修复）

### 1. SPARQL 注入风险 — `predicate` 参数未校验 (`api/ontology.py:1116-1170`)

`_handle_add_individual_property` 和 `_handle_remove_individual_property` 中的 `predicate` 字段来自用户请求体，仅做了 `.strip()`，未通过 `_validate_uri()` 校验，直接拼接进 SPARQL 语句：

```python
# line 1116-1128
predicate = body.get("predicate", "").strip()  # ⚠️ 无 URI 校验
# ...
triples = f"<{uri}> <{predicate}> {object_val} ."  # 直接拼接
_sparql_update(store, f"INSERT DATA {{ GRAPH <{graph_uri}> {{ {triples} }} }}")
```

**建议**：对 `predicate` 调用 `_validate_uri_or_bad(handler, predicate, "predicate")`，与 `uri`、`domain`、`range`、`parent` 保持一致。

### 2. 调试 `print()` 遗留 (`api/ontology.py:517`)

```python
print(f"HANDLE_GET: _handle_get_individual_properties, path={parsed.path}")
```

生产环境中 `print` 输出会泄露内部路径信息到 server stdout，且无法通过日志级别控制。

**建议**：改为 `logger.debug(...)`。

### 3. 敏感信息可能泄漏到异常消息 (`api/ontology.py:533-534`)

```python
except Exception as exc:
    logger.exception("Ontology API error: %s", exc)
    j(handler, {"error": str(exc)}, status=500)  # ⚠️ 直接返回异常消息
```

`str(exc)` 可能包含文件路径、数据库连接字符串等内部信息。

**建议**：返回通用错误消息（如 `"Internal server error"`），详细信息只记入日志。

---

## 🟡 中等问题（建议修复）

### 4. `_get_store()` 线程安全隐患 (`api/ontology.py:361-369`)

```python
def _get_store():
    global _KG_STORE_CACHE
    if _KG_STORE_CACHE is not None:  # 第一次检查（无锁）
        return _KG_STORE_CACHE
    # ... 创建新 store（无锁保护，可能被多个线程并发创建）
    mods = _load_kg_modules()
    cfg = mods["config"].load_config()
    _KG_STORE_CACHE = mods["stores"].create_store(cfg)
    return _KG_STORE_CACHE
```

与 `_load_kg_modules()` 不同，`_get_store()` 没有使用 `_KG_MODULES_LOCK`。在多线程并发请求下，可能创建多个 store 实例（资源浪费、可能导致连接泄漏）。

**建议**：复用 `_KG_MODULES_LOCK` 保护 store 创建，或采用双重检查锁定模式。

### 5. `_handle_export` 下载模式绕过标准响应路径 (`api/ontology.py:1543-1556`)

```python
handler.send_response(200)
handler.send_header("Content-Type", ...)
# ...
handler.wfile.write(data_bytes)  # 如果 write 失败，headers 已发送
```

直接操作 `handler.wfile` 绕过了项目标准的 `j()`/`bad()` 响应辅助函数，且缺少安全头设置（代码中注释了 `_security_headers 不可达`）。

**建议**：统一使用项目响应辅助函数或至少补充安全头（`X-Content-Type-Options` 已设置，缺失 `X-Frame-Options`、`Referrer-Policy` 等）。

### 6. `_handle_list_graphs` 中 `scope` 直接拼入 SPARQL 字符串 (`api/ontology.py:1616`)

```python
f" FILTER(STRSTARTS(STR(?g), \"{KG_BASE}/{scope}/\")) "
```

`scope` 包含 `/` 且来自 `resolve_scope_ontology` 的受控集合，但未对 SPARQL 字符串上下文做转义。虽然当前 scope 来源可信，但如果未来 scope 来源扩大，这里有注入风险。

**建议**：对 scope 值也用 `_sparql_escape` 处理或确保 scope 值不含 SPARQL 特殊字符。

---

## 🟢 代码质量问题（建议改进）

### 7. 超大文件

`api/ontology.py` (2,442 行) 和 `static/plugins-manage.js` (1,236 行) 包含多个职责。

**建议**：随功能增长，将 `ontology.py` 按领域拆分为：
- `api/ontology/classes.py`
- `api/ontology/properties.py`
- `api/ontology/individuals.py`
- `api/ontology/sparql.py`
- `api/ontology/import_export.py`
- `api/ontology/annotations.py`
- `api/ontology/graph_overview.py`

### 8. 大量函数内 import (`api/ontology.py`)

`from rdflib import Graph, URIRef, BNode, Literal` 出现在 10+ 个函数中，每次调用都重新 import。虽然 Python import 有缓存，但代码重复度高。

**建议**：将稳定依赖提到模块顶部。

### 9. `_handle_upsert_annotation` 与 `_handle_upsert_comment` 逻辑重复

两个函数（~80 行）有 ~70% 相同的 OA 评论创建逻辑。

**建议**：提取公共 `_create_oa_comment(handler, entity_uri, body, namespace, scope)` 函数。

### 10. 字符串拼接 SPARQL 可读性差

大量 SPARQL 通过 f-string 拼接（如 `ontology.py:666-676`），嵌套引号和花括号使代码难以维护。

**建议**：考虑引入 SPARQL 模板或参数化查询辅助函数。

### 11. `__import__('time').time()` 动态调用 (`api/ontology.py:1545`)

```python
filename = f"ontology-{namespace}-{int(__import__('time').time())}.{ext}"
```

**建议**：改为顶部 `from time import time` 然后使用 `int(time())`。

### 12. 前端使用 `innerHTML` — 已做转义但需持续警惕

`plugins-manage.js`、`ontology-panel.js` 等文件大量使用 `innerHTML` 渲染动态内容。经检查，所有用户数据均通过 `esc()`/`_esc()` 函数进行了 HTML 转义。

✅ **当前实现安全**，但建议 Code Review 时将 XSS 防护作为强制检查项。

---

## ✅ 做得好的地方

1. **SPARQL 注入防护体系完整** — `_validate_uri()` 用正则 `[<>\s"{}|^\`\\]` 检查 URI，在几乎所有 SPARQL 拼接点前调用
2. **多层写保护** — `_check_write_allowed()` 按 scope/namespace 严格控制写权限，skills-kg 只读、global 不可写
3. **CSRF 保护** — `handle_post`/`handle_delete` 入口统一通过 `_check_csrf(handler)` 检查
4. **KG 插件健康检查降级** — `/health` 端点允许在不完整环境中优雅降级而非崩溃
5. **规则文件上传校验** — 扩展名校验、大小限制（5MB）、UTF-8 解码校验、格式校验四层防护
6. **批量 INSERT 分批** — RDF 导入时按 500 三元组批量写入，避免单次 SPARQL 过长
7. **`.env` 注入防护** — `_write_env_file` 拒绝含换行符的值，并使用原子写入（tempfile + os.replace）
8. **URI 严格校验** — v3 新增 `_validate_uri_strict()` 支持 localName 和完整 URI 两种模式，防止不规范输入
9. **OAuth 与 API key 分离** — 在 `providers.py` 中清晰区分 OAuth 提供者和 API key 提供者，避免误操作
10. **插件管理 RBAC** — `_is_admin()` 多层回退检查（auth module → member role → fail-closed），安全默认值

---

## 总结

| 级别 | 数量 | 说明 |
|------|------|------|
| 🔴 严重 | 3 | SPARQL 注入（predicate）、调试 print、异常消息泄漏 |
| 🟡 中等 | 3 | 线程安全、响应路径绕过、scope 拼接 |
| 🟢 建议 | 6 | 代码结构、重复代码、可维护性 |

**整体评价**：代码质量较高，SPARQL 注入防护体系设计合理。主要问题集中在少数遗漏的输入校验点（predicate 参数）和一处调试代码遗留。建议在后续 cleanup PR 中优先修复 3 个严重问题。
