"""
MongoDB 聚合管道 → SQL 转换器：多方言差异测试套件（SQLite / MySQL / PostgreSQL）

本文件是项目唯一的测试入口，整体按「测试三方言差异」组织，并按 MongoDB pipeline
的复杂度从简单到复杂分层：

  第 0 层  方言工厂 / 未知方言
  第 1 层  单阶段简单管道（match / project / group / sort+limit+skip / count）
  第 2 层  多阶段中等管道（match+project、addFields+group、match+group+sort+limit、lookup）
  第 3 层  复杂管道（完整 CTE、管道式 lookup、switch+group、lookup+unwind+group）
  第 4 层  JSON / 数组算子（SQLite 原生；MySQL / PostgreSQL 回退 + 警告）
  第 5 层  SQLite 真实引擎执行验证（唯一可用的参考引擎）

设计原则：
- 每一条用例都断言「三方言差异」或「三方言公共结构」，不保留与方言无关的独立断言。
- 方言差异通过 `context.dialect.*` 注入，断言落在各方言专属 SQL 片段上，
  例如 concat: `||`(sqlite/pg) vs `CONCAT()`(mysql)。
- MySQL / PostgreSQL 无可用引擎，仅做结构断言；SQLite 为参考引擎，额外做真实执行。
- JSON / 数组类算子在 MySQL / PostgreSQL 下尚未实现，断言回退为 SQLite 风格语法 + 警告。

运行：
    .venv/Scripts/python.exe -m pytest tests/test_dialects.py -v
"""

import re
import sqlite3

import pytest

from mongo_2_sql.converter import convert_mongo_pipeline_to_sql as conv
from mongo_2_sql.dialects import (
    MySQLDialect,
    PostgreSQLDialect,
    SQLiteDialect,
    get_dialect,
)

DIALECTS = ("sqlite", "mysql", "postgresql")


# --------------------------------------------------------------------------- #
# 辅助函数
# --------------------------------------------------------------------------- #
def norm(sql: str) -> str:
    """折叠所有空白为单空格，便于做对格式不敏感的子串断言。"""
    return re.sub(r"\s+", " ", sql).strip()


def convert_all(pipeline, collection: str = "t"):
    """
    对同一条 MongoDB 管道生成三种方言的 SQL。

    Returns:
        dict: { dialect: (sql, meta) }
    """
    return {d: conv(pipeline, collection, dialect=d) for d in DIALECTS}


def sql_of(sql_map) -> dict:
    return {d: sql for d, (sql, _) in sql_map.items()}


def meta_of(sql_map) -> dict:
    return {d: meta for d, (_, meta) in sql_map.items()}


def assert_common(sql_map, *tokens: str) -> None:
    """
    断言这些 token 在三种方言的 SQL 中都出现（公共结构）。

    注意：token 与目标 SQL 都先折叠空白，避免 sqlparse 多行重排导致
    形如 ``CASE WHEN ... END`` 的长 token 匹配失败。
    """
    for tok in tokens:
        tok_n = norm(tok)
        for d, (sql, _) in sql_map.items():
            assert tok_n in norm(sql), f"[{d}] 期望出现 {tok!r}，实际 SQL:\n{sql}"


def assert_no_dialect_diff(sql_map) -> None:
    """
    断言三种方言生成的（折叠空白后）SQL 完全一致——用于那些本不应有差异的管道。
    """
    norms = {d: norm(sql) for d, (sql, _) in sql_map.items()}
    first = norms["sqlite"]
    for d in DIALECTS[1:]:
        assert norms[d] == first, (
            f"方言 {d} 与 sqlite 产生差异:\n  sqlite: {first}\n  {d}: {norms[d]}"
        )


# --------------------------------------------------------------------------- #
# 第 0 层：方言工厂
# --------------------------------------------------------------------------- #
def test_get_dialect_factory():
    assert isinstance(get_dialect("sqlite"), SQLiteDialect)
    assert isinstance(get_dialect("mysql"), MySQLDialect)
    assert isinstance(get_dialect("postgresql"), PostgreSQLDialect)
    assert isinstance(get_dialect("pg"), PostgreSQLDialect)
    # 大小写不敏感
    assert isinstance(get_dialect("MySQL"), MySQLDialect)


def test_get_dialect_unknown_raises():
    with pytest.raises(ValueError):
        get_dialect("oracle")


# --------------------------------------------------------------------------- #
# 第 1 层：单阶段简单管道
# --------------------------------------------------------------------------- #
def test_simple_match_type_dialect_diff():
    # $match + $type：同一语义在三方言下实现完全不同
    sql_map = convert_all([{"$match": {"name": {"$type": "string"}, "age": {"$gte": 18}}}])
    n = {d: norm(sql) for d, (sql, _) in sql_map.items()}

    # 公共结构：过滤条件与比较算子
    assert_common(sql_map, "WHERE 1=1", "(t.age >= 18)")

    # 方言差异：类型判定
    assert "TYPEOF(t.name) = 'text'" in n["sqlite"]
    assert "REGEXP" in n["mysql"]  # MySQL 用 REGEXP 近似判定字符串
    assert "pg_typeof(t.name)" in n["postgresql"]  # PostgreSQL 用 pg_typeof


def test_simple_project_concat_dialect_diff():
    # 字符串拼接：SQLite / PG 用 ||，MySQL 用 CONCAT()
    sql_map = convert_all([{"$project": {"f": {"$concat": ["$a", "-", "$b"]}}}])
    n = {d: norm(sql) for d, (sql, _) in sql_map.items()}

    assert "(t.a || '-' || t.b)" in n["sqlite"]
    assert "(t.a || '-' || t.b)" in n["postgresql"]
    assert "CONCAT(t.a, '-', t.b)" in n["mysql"]


def test_simple_project_trim_dialect_diff():
    # TRIM(chars)：SQLite 两参写法，MySQL / PG 用 TRIM(BOTH ... FROM ...)
    sql_map = convert_all([{"$project": {"n": {"$trim": {"input": "$name", "chars": "x"}}}}])
    n = {d: norm(sql) for d, (sql, _) in sql_map.items()}

    assert "TRIM(t.name, 'x')" in n["sqlite"]
    assert "TRIM(BOTH 'x' FROM t.name)" in n["mysql"]
    assert "TRIM(BOTH 'x' FROM t.name)" in n["postgresql"]


def test_simple_project_substr_dialect_diff():
    # 子串：SQLite / MySQL 用 SUBSTR/SUBSTRING，PG 用 FROM ... FOR 语法
    sql_map = convert_all([{"$project": {"p": {"$substr": ["$name", 0, 3]}}}])
    n = {d: norm(sql) for d, (sql, _) in sql_map.items()}

    # 三种方言都完成 MongoDB 0-based -> SQL 1-based 的 +1 转换
    assert "SUBSTR(t.name, (0) + 1, 3)" in n["sqlite"]
    assert "SUBSTRING(t.name, (0) + 1, 3)" in n["mysql"]
    assert "SUBSTRING(t.name FROM (0) + 1 FOR 3)" in n["postgresql"]


def test_simple_project_datetostring_dialect_diff():
    # 日期格式化：STRFTIME / DATE_FORMAT / TO_CHAR 三方各异
    sql_map = convert_all(
        [{"$project": {"d": {"$dateToString": {"date": "$birth", "format": "%Y-%m-%d"}}}}]
    )
    n = {d: norm(sql) for d, (sql, _) in sql_map.items()}

    assert "STRFTIME('%Y-%m-%d', t.birth)" in n["sqlite"]
    assert "DATE_FORMAT(t.birth, '%Y-%m-%d')" in n["mysql"]
    assert "TO_CHAR(t.birth, 'YYYY-MM-DD')" in n["postgresql"]


def test_simple_project_tostring_dialect_diff():
    # 类型转换：SQLite / PG 用 TEXT，MySQL 用 CHAR
    sql_map = convert_all([{"$project": {"s": {"$toString": "$age"}}}])
    n = {d: norm(sql) for d, (sql, _) in sql_map.items()}

    assert "CAST(t.age AS TEXT)" in n["sqlite"]
    assert "CAST(t.age AS CHAR)" in n["mysql"]
    assert "CAST(t.age AS TEXT)" in n["postgresql"]


def test_simple_group_common_structure():
    # $group 在三种方言下结构完全一致（标准聚合）
    sql_map = convert_all([{"$group": {"_id": "$cat", "c": {"$sum": 1}}}])
    assert_common(sql_map, "GROUP BY t.cat", "COUNT(*) AS c")
    assert_no_dialect_diff(sql_map)


def test_simple_sort_limit_skip_common_structure():
    # 排序 / 分页在三种方言下结构完全一致
    sql_map = convert_all([{"$sort": {"age": -1}}, {"$skip": 5}, {"$limit": 10}])
    assert_common(sql_map, "ORDER BY t.age DESC", "LIMIT 10", "OFFSET 5")
    assert_no_dialect_diff(sql_map)


def test_simple_count_common_structure():
    # $count 在三种方言下结构一致，且上游 $match 必须下沉到 CTE 内
    sql_map = convert_all([{"$match": {"age": {"$gt": 18}}}, {"$count": "total"}])
    n = {d: norm(sql) for d, (sql, _) in sql_map.items()}

    assert_common(sql_map, "COUNT(*) AS total")
    for d in DIALECTS:
        assert "(t.age > 18)" in n[d], f"[{d}] $match 条件未下沉到 CTE"


# --------------------------------------------------------------------------- #
# 第 2 层：多阶段中等管道
# --------------------------------------------------------------------------- #
def test_medium_match_project_concat_sort():
    # match + project(concat) + sort：concat 差异 + ORDER BY 公共结构
    sql_map = convert_all([
        {"$match": {"age": {"$gte": 18}}},
        {"$project": {"f": {"$concat": ["$a", "$b"]}}},
        {"$sort": {"f": 1}},
    ])
    n = {d: norm(sql) for d, (sql, _) in sql_map.items()}

    assert "(t.a || t.b)" in n["sqlite"]
    assert "(t.a || t.b)" in n["postgresql"]
    assert "CONCAT(t.a, t.b)" in n["mysql"]
    assert_common(sql_map, "WHERE 1=1", "ORDER BY t.f ASC")


def test_medium_addfields_group_no_diff():
    # addFields(算术) + group：结构上三种方言完全一致（无专属函数差异）
    sql_map = convert_all([
        {"$addFields": {"d": {"$multiply": ["$price", "$qty"]}}},
        {"$group": {"_id": "$cat", "t": {"$sum": "$d"}}},
    ])
    assert_common(sql_map, "SUM(t.d) AS t", "GROUP BY t.cat", "(t.price * t.qty) AS d")
    assert_no_dialect_diff(sql_map)


def test_medium_match_group_sort_limit():
    # match + group + sort + limit：CTE + 聚合 + 排序分页，公共结构一致
    sql_map = convert_all([
        {"$match": {"status": "active"}},
        {"$group": {"_id": "$cat", "c": {"$sum": 1}}},
        {"$sort": {"c": -1}},
        {"$limit": 3},
    ])
    assert_common(
        sql_map,
        "WITH cte_1 AS",
        "GROUP BY t.cat",
        "ORDER BY t.c DESC",
        "LIMIT 3",
    )
    assert_no_dialect_diff(sql_map)


def test_medium_lookup_equi_common_structure():
    # 等值 $lookup：LEFT JOIN 结构在三方言下一致
    sql_map = convert_all([
        {"$lookup": {"from": "orders", "localField": "_id", "foreignField": "cid", "as": "o"}}
    ])
    assert_common(sql_map, "LEFT JOIN orders AS o ON t._id = o.cid")
    assert_no_dialect_diff(sql_map)


# --------------------------------------------------------------------------- #
# 第 3 层：复杂管道
# --------------------------------------------------------------------------- #
def test_complex_full_cte_pipeline():
    # 完整 CTE 管道：match -> project -> group -> match -> sort -> limit
    pipeline = [
        {"$match": {"status": "active", "age": {"$gte": 18}}},
        {"$project": {"name": 1, "category": 1, "amount": 1}},
        {"$group": {"_id": "$category", "total": {"$sum": "$amount"}, "count": {"$sum": 1}}},
        {"$match": {"total": {"$gte": 10}}},
        {"$sort": {"total": -1}},
        {"$limit": 5},
    ]
    sql_map = convert_all(pipeline)
    assert_common(
        sql_map,
        "WITH cte_1 AS",
        "GROUP BY t.category",
        "ORDER BY t.total DESC",
        "LIMIT 5",
        "(t.total >= 10)",
    )
    assert_no_dialect_diff(sql_map)


def test_complex_lookup_pipeline_cte():
    # 管道式 $lookup（let + $expr）：子查询必须定义为 CTE 并在 JOIN 中引用
    pipeline = [
        {"$lookup": {
            "from": "orders", "let": {"uid": "$_id"},
            "pipeline": [{"$match": {"$expr": {"$eq": ["$cid", "$$uid"]}}}], "as": "o"}}
    ]
    sql_map = convert_all(pipeline)
    assert_common(
        sql_map,
        "WITH cte_1 AS",
        "LEFT JOIN cte_1 AS o ON o.cid = t._id",
    )
    assert_no_dialect_diff(sql_map)


def test_complex_switch_group_sort():
    # switch + group + sort + limit：条件分支 CASE WHEN 在三方一致
    pipeline = [
        {"$addFields": {"g": {"$switch": {
            "branches": [{"case": {"$gte": ["$score", 90]}, "then": "A"}],
            "default": "B"}}}},
        {"$group": {"_id": "$g", "n": {"$sum": 1}}},
        {"$sort": {"n": -1}},
        {"$limit": 5},
    ]
    sql_map = convert_all(pipeline)
    assert_common(
        sql_map,
        "CASE WHEN (t.score >= 90) THEN 'A' ELSE 'B' END AS g",
        "GROUP BY t.g",
        "ORDER BY t.n DESC",
        "LIMIT 5",
    )
    assert_no_dialect_diff(sql_map)


def test_complex_lookup_unwind_group():
    # lookup + unwind + group：
    # - SQLite 原生展开 JSON 数组，无警告
    # - MySQL / PostgreSQL 回退 SQLite 风格 JSON_EACH 并产生警告
    pipeline = [
        {"$lookup": {"from": "orders", "localField": "_id", "foreignField": "cid", "as": "o"}},
        {"$unwind": "$o"},
        {"$group": {"_id": "$category", "n": {"$sum": 1}}},
    ]
    sql_map = convert_all(pipeline)
    n = {d: norm(sql) for d, (sql, _) in sql_map.items()}
    m = meta_of(sql_map)

    # 公共结构
    assert_common(sql_map, "LEFT JOIN orders AS o ON t._id = o.cid", "GROUP BY t.category")

    # SQLite 原生，无警告（数组列带 NULL/JSON_VALID 保护后展开）
    assert "CROSS JOIN JSON_EACH(CASE WHEN t.o IS NULL OR NOT JSON_VALID(t.o)" in n["sqlite"]
    assert not m["sqlite"]["warnings"]

    # MySQL / PG 回退 + 警告
    for d in ("mysql", "postgresql"):
        assert "CROSS JOIN JSON_EACH(CASE WHEN t.o IS NULL OR NOT JSON_VALID(t.o)" in n[d]
        assert any("not yet supported" in w for w in m[d]["warnings"]), m[d]["warnings"]


# --------------------------------------------------------------------------- #
# 第 4 层：JSON / 数组算子（SQLite 原生；MySQL / PG 回退 + 警告）
# --------------------------------------------------------------------------- #
def test_json_operators_native_in_sqlite():
    # 在 SQLite 下，JSON / 数组算子原生支持，不应产生 "not yet supported" 警告
    pipeline = [{"$project": {
        "sz": {"$size": "$tags"},
        "arr": {"$slice": ["$tags", 2]},
        "ia": {"$isArray": "$tags"},
        "ca": {"$concatArrays": ["$a", "$b"]},
    }}]
    sql, meta = conv(pipeline, "t", dialect="sqlite")
    n = norm(sql)
    assert "JSON_ARRAY_LENGTH(t.tags)" in n
    assert "JSON_EACH(t.tags)" in n
    assert not any("not yet supported" in w for w in meta["warnings"])


@pytest.mark.parametrize("dialect", ["mysql", "postgresql"])
def test_json_operators_fallback_in_mysql_pg(dialect):
    # 在 MySQL / PostgreSQL 下，JSON / 数组算子尚未实现，回退 SQLite 风格语法并告警
    pipeline = [{"$project": {
        "sz": {"$size": "$tags"},
        "arr": {"$slice": ["$tags", 2]},
        "ia": {"$isArray": "$tags"},
    }}]
    sql, meta = conv(pipeline, "t", dialect=dialect)
    n = norm(sql)
    # 回退为 SQLite 风格 JSON 函数
    assert "JSON_ARRAY_LENGTH(t.tags)" in n
    assert "JSON_EACH(t.tags)" in n
    # 必须产生明确警告
    assert any("not yet supported" in w for w in meta["warnings"]), meta["warnings"]


@pytest.mark.parametrize("dialect", ["mysql", "postgresql"])
def test_unwind_json_fallback_in_mysql_pg(dialect):
    # $unwind 在 MySQL / PostgreSQL 下回退 SQLite 风格 JSON_EACH 并告警
    sql, meta = conv([{"$unwind": "$tags"}], "t", dialect=dialect)
    n = norm(sql)
    assert "CROSS JOIN JSON_EACH(CASE WHEN t.tags IS NULL OR NOT JSON_VALID(t.tags)" in n
    assert any("not yet supported" in w or "JSON" in w for w in meta["warnings"]), meta["warnings"]


# --------------------------------------------------------------------------- #
# 第 5 层：SQLite 真实引擎执行验证（参考引擎）
# --------------------------------------------------------------------------- #
@pytest.fixture()
def db() -> sqlite3.Connection:
    """构造带 JSON 数组字段的内存数据库，作为 SQLite 方言的参考执行环境。"""
    conn = sqlite3.connect(":memory:")
    conn.execute(
        "CREATE TABLE users("
        "_id INTEGER, name TEXT, age INT, score INT, "
        "category TEXT, tags TEXT, a TEXT, b TEXT)"
    )
    conn.executemany(
        "INSERT INTO users VALUES (?,?,?,?,?,?,?,?)",
        [
            (1, "  Alice ", 30, 95, "x", '["p","q","r","s"]', "[1,2]", "[3,4]"),
            (2, "Bob", 17, 50, "y", '["m"]', "[5]", "[6]"),
            (3, "Carol", 41, 72, "x", '["u","v"]', "[7]", "[8]"),
        ],
    )
    conn.execute("CREATE TABLE orders(_id INTEGER, cid INTEGER, amt INT)")
    conn.executemany(
        "INSERT INTO orders VALUES (?,?,?)", [(1, 1, 100), (2, 1, 50), (3, 2, 20)]
    )
    conn.commit()
    return conn


def run_sqlite(db: sqlite3.Connection, pipeline, collection: str = "users"):
    """用 SQLite 参考引擎真实执行生成的 SQL，返回结果行。"""
    sql, _ = conv(pipeline, collection, dialect="sqlite")
    try:
        return db.execute(sql).fetchall()
    except sqlite3.Error as exc:  # pragma: no cover - 失败时输出 SQL 便于定位
        pytest.fail(f"生成的 SQLite SQL 无法执行: {exc}\n{sql}")


def test_exec_simple_match_count(db):
    # 简单管道：match + count
    rows = run_sqlite(db, [{"$match": {"age": {"$gt": 18}}}, {"$count": "total"}])
    assert rows == [(2,)]


def test_exec_medium_group(db):
    # 中等管道：group
    rows = run_sqlite(db, [{"$group": {"_id": "$category", "cnt": {"$sum": 1}}}])
    assert len(rows) == 2


def test_exec_medium_concat(db):
    # 中等管道：project + concat（验证 || 拼接真实生效）
    rows = run_sqlite(db, [{"$project": {"f": {"$concat": ["$name", "-", "$category"]}}}])
    assert rows[1][0] == "Bob-y"


def test_exec_complex_switch(db):
    # 复杂管道：switch 分支真实计算
    rows = run_sqlite(db, [{"$project": {"lvl": {"$switch": {"branches": [
        {"case": {"$gte": ["$score", 90]}, "then": "A"},
        {"case": {"$gte": ["$score", 60]}, "then": "B"}], "default": "C"}}}}])
    assert [r[0] for r in rows] == ["A", "C", "B"]


def test_exec_complex_cte_pipeline(db):
    # 复杂管道：match + addFields + group + sort + limit
    rows = run_sqlite(db, [
        {"$match": {"age": {"$gte": 18}}},
        {"$addFields": {"grade": {"$switch": {
            "branches": [{"case": {"$gte": ["$score", 90]}, "then": "A"}],
            "default": "B"}}}},
        {"$group": {"_id": "$grade", "n": {"$sum": 1}}},
        {"$sort": {"n": -1}},
        {"$limit": 5},
    ])
    assert rows


def test_exec_lookup_equi(db):
    # 等值 $lookup：生成 LEFT JOIN，可在 SQLite 真实执行（JOIN 结构验证）
    rows = run_sqlite(db, [
        {"$lookup": {"from": "orders", "localField": "_id",
                     "foreignField": "cid", "as": "o"}},
    ])
    # 至少应关联出订单数据（_id=1 的用户关联 2 条订单）
    assert any(r[-1] for r in rows)


def test_exec_unwind_base_column(db):
    # $unwind 作用于基表 JSON 列（tags）时可真实执行
    rows = run_sqlite(db, [{"$unwind": "$tags"}])
    # 4 + 1 + 2 = 7 个数组元素
    assert len(rows) == 7


def test_exec_lookup_pipeline_cte(db):
    # 管道式 $lookup（let + $expr）：子查询定义为 CTE，可在 SQLite 执行
    rows = run_sqlite(db, [
        {"$lookup": {
            "from": "orders", "let": {"uid": "$_id"},
            "pipeline": [{"$match": {"$expr": {"$eq": ["$cid", "$$uid"]}}}], "as": "o"}},
    ])
    assert rows


def test_exec_json_operators(db):
    # JSON / 数组算子：size / slice / isArray / concatArrays 在 SQLite 下真实可算
    rows = run_sqlite(db, [{"$project": {
        "sz": {"$size": "$tags"},
        "arr": {"$slice": ["$tags", 2]},
        "ia": {"$isArray": "$tags"},
    }}])
    assert [r[0] for r in rows] == [4, 1, 2]
    assert all(r[2] == 1 for r in rows)  # isArray 全为真


if __name__ == "__main__":
    import sys

    import pytest

    sys.exit(pytest.main([__file__, "-q"]))
