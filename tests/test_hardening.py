
"""
硬化回归测试：审计修复点的行为锁定。

覆盖：
- SQL 注入面（$regex / $size / 字符串字面量转义）
- null 语义（IS NULL / IS NOT NULL）
- 静默丢弃 -> 显式报错（未知算子 / $first / $last / 排除投影 / $meta 排序）
- 位置语义（limit/skip 在 CTE 内层生效、$skip 单独出现的三方言写法、
  多 $limit 取 min / 多 $skip 累加）
- 保留字字段强制引用
- $lookup 硬化（无关联条件报错、let 必须字段引用）
- $unwind 可见性（默认丢 NULL/空、preserve 保留）
- $all 元素级匹配（子串陷阱）
- CLI 警告输出与 --strict 退出码

运行：
    .venv/Scripts/python.exe -m pytest tests/test_hardening.py -v
"""

import re
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from mongo_2_sql.converter import convert_mongo_pipeline_to_sql as conv

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def norm(sql: str) -> str:
    return re.sub(r"\s+", " ", sql).strip()


@pytest.fixture()
def db() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.execute(
        "CREATE TABLE users("
        "_id INTEGER, name TEXT, age INT, score INT, category TEXT, tags TEXT)"
    )
    conn.executemany(
        "INSERT INTO users VALUES (?,?,?,?,?,?)",
        [
            (1, "Alice", 30, 95, "x", '["a","b"]'),
            (2, "Bob", 17, None, "y", '["ab"]'),   # score NULL；tags 含 "ab" 子串陷阱
            (3, "Carol", 41, 72, "x", None),        # tags NULL
            (4, "Dan", 25, 60, "z", "[]"),          # tags 空数组
        ],
    )
    conn.commit()
    return conn


def run(db, pipeline):
    sql, _ = conv(pipeline, "users", dialect="sqlite")
    try:
        return db.execute(sql).fetchall()
    except sqlite3.Error as exc:
        pytest.fail(f"generated SQL failed: {exc}\n{sql}")


# --------------------------------------------------------------------------- #
# 注入面
# --------------------------------------------------------------------------- #
def test_match_regex_injection_stays_literal(db):
    payload = "a' OR 1=1 -- "
    sql, _ = conv([{"$match": {"name": {"$regex": payload}}}], "users", dialect="sqlite")
    # 单引号必须被转义（成对出现），而不是截断字符串
    assert "''" in sql
    rows = run(db, [{"$match": {"name": {"$regex": payload}}}])
    assert rows == []


def test_match_regex_injection_mysql():
    payload = "a' OR 1=1 -- "
    sql, _ = conv([{"$match": {"name": {"$regex": payload}}}], "users", dialect="mysql")
    n = norm(sql)
    # MySQL: 转义后的字面量 + ESCAPE '!'
    assert "%a'' OR 1=1 -- %'" in n
    assert "ESCAPE '!'" in n


def test_match_regex_unsupported_features_raise():
    for pattern in ("a+b", "[abc]", "a|b", "(ab)"):
        with pytest.raises(RuntimeError):
            conv([{"$match": {"name": {"$regex": pattern}}}], "users")
    # 裸点号是支持的（转为 LIKE 的 _，且 _ 本身按 ESCAPE 字符转义）
    sql, _ = conv([{"$match": {"name": {"$regex": "Ali.ce"}}}], "users")
    assert "Ali\\_ce" in norm(sql)


def test_size_injection_raises():
    with pytest.raises(RuntimeError):
        conv([{"$match": {"tags": {"$size": "1; DROP TABLE users--"}}}], "users")


def test_string_literal_escaping(db):
    # 含单引号的常量必须安全转义且真实命中
    rows = run(db, [{"$match": {"name": "Bob"}}, {"$project": {"f": {"$concat": ["$name", "o'"]}}}])
    assert rows[0][0] == "Bobo'"


# --------------------------------------------------------------------------- #
# null 语义
# --------------------------------------------------------------------------- #
def test_match_null_is_null(db):
    rows = run(db, [{"$match": {"score": None}}])
    assert len(rows) == 1
    assert rows[0][1] == "Bob"


def test_match_ne_null(db):
    rows = run(db, [{"$match": {"score": {"$ne": None}}}])
    assert len(rows) == 3


def test_match_in_nin_empty(db):
    assert run(db, [{"$match": {"name": {"$in": []}}}]) == []
    assert len(run(db, [{"$match": {"name": {"$nin": []}}}])) == 4


# --------------------------------------------------------------------------- #
# 静默丢弃 -> 显式报错
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("pipeline", [
    [{"$match": {"a": {"$unknownOp": 1}}}],
    [{"$project": {"x": {"$unknownOp": 1}}}],
    [{"$addFields": {"x": {"$unknownOp": 1}}}],
    [{"$group": {"_id": "$category", "y": {"$unknownOp": 1}}}],
    [{"$project": {"x": {"$push": 1}}}],
    [{"$project": {"x": {"$first": "$name"}}}],
    [{"$group": {"_id": "$category", "y": {"$first": "$name"}}}],
    [{"$sort": {"age": 0}}],
    [{"$sort": {"age": {"$meta": "textScore"}}}],
    [{"$project": {"name": 0}}],
    [{"$project": {"_id": 0}}],
    [{"$match": {"a.b": 1}}],
    [{"$match": {"$expr": {"$gt": ["$age", 1]}}}],
    [{"$match": {"$where": "true"}}],
    [{"$match": {"tags": {"$elemMatch": {"$eq": "a"}}}}],
])
def test_unsupported_raises(pipeline):
    with pytest.raises(RuntimeError):
        conv(pipeline, "users")


def test_exclusion_project_error_message():
    with pytest.raises(RuntimeError, match="Exclusion"):
        conv([{"$project": {"name": 0}}], "users")


# --------------------------------------------------------------------------- #
# 位置语义
# --------------------------------------------------------------------------- #
def test_limit_applies_before_group(db):
    # 排序 + 截断 + 分组：分组只能看到前 2 行（age desc: Carol 41, Alice 30）
    rows = run(db, [
        {"$sort": {"age": -1}},
        {"$limit": 2},
        {"$group": {"_id": "$category", "cnt": {"$sum": 1}}},
    ])
    assert rows == [("x", 2)]


def test_skip_alone_dialect_forms():
    pipe = [{"$skip": 2}]
    ns = {d: norm(conv(pipe, "users", dialect=d)[0]) for d in ("sqlite", "mysql", "postgresql")}
    assert "LIMIT -1 OFFSET 2" in ns["sqlite"]
    assert "LIMIT 18446744073709551615 OFFSET 2" in ns["mysql"]
    assert "OFFSET 2" in ns["postgresql"]
    assert "LIMIT" not in ns["postgresql"]


def test_multiple_limits_take_min_and_skips_accumulate():
    sql, _ = conv([{"$limit": 5}, {"$limit": 3}], "users")
    assert "LIMIT 3" in norm(sql)
    sql2, _ = conv([{"$skip": 2}, {"$skip": 3}], "users")
    assert "OFFSET 5" in norm(sql2)


def test_limit_skip_types_rejected():
    with pytest.raises(RuntimeError):
        conv([{"$limit": 2.5}], "users")
    with pytest.raises(RuntimeError):
        conv([{"$limit": True}], "users")
    with pytest.raises(RuntimeError):
        conv([{"$skip": -1}], "users")


# --------------------------------------------------------------------------- #
# 保留字引用
# --------------------------------------------------------------------------- #
def test_reserved_word_field_quoted():
    pipe = [{"$match": {"order": 1}}]
    nsql = norm(conv(pipe, "users", dialect="sqlite")[0])
    nmy = norm(conv(pipe, "users", dialect="mysql")[0])
    assert '"t"."order" = 1' in nsql
    assert "`t`.`order` = 1" in nmy


# --------------------------------------------------------------------------- #
# $lookup 硬化
# --------------------------------------------------------------------------- #
def test_pipeline_lookup_without_join_condition_raises():
    with pytest.raises(RuntimeError, match="join condition"):
        conv([{
            "$lookup": {
                "from": "orders", "let": {"uid": "$_id"},
                "pipeline": [{"$project": {"cid": 1}}], "as": "o",
            }
        }], "users")


def test_pipeline_lookup_let_must_be_field_ref():
    with pytest.raises(RuntimeError):
        conv([{
            "$lookup": {
                "from": "orders", "let": {"uid": 5},
                "pipeline": [{"$match": {"$expr": {"$eq": ["$cid", "$$uid"]}}}], "as": "o",
            }
        }], "users")


# --------------------------------------------------------------------------- #
# $unwind 可见性
# --------------------------------------------------------------------------- #
def test_unwind_default_drops_null_and_empty(db):
    # 2 (Alice) + 1 (Bob) = 3；Carol(NULL) 与 Dan(空) 被丢弃
    rows = run(db, [{"$unwind": "$tags"}])
    assert len(rows) == 3


def test_unwind_preserve_keeps_null_and_empty(db):
    pipe = [{"$unwind": {"path": "$tags", "preserveNullAndEmptyArrays": True}}]
    sql, _ = conv(pipe, "users", dialect="sqlite")
    assert "LEFT JOIN" in norm(sql)
    rows = run(db, pipe)
    # 2 + 1 + 1(NULL 保留) + 1(空保留) = 5
    assert len(rows) == 5


def test_unwind_include_array_index(db):
    # 行中应出现数组下标列（0..n）
    sql, _ = conv([{"$unwind": {"path": "$tags", "includeArrayIndex": "idx"}}], "users")
    cur = db.execute(sql)
    names = [d[0] for d in cur.description]
    assert "idx" in names


# --------------------------------------------------------------------------- #
# $all 元素级匹配
# --------------------------------------------------------------------------- #
def test_all_matches_elements_not_substrings(db):
    # Bob 的 tags 是 ["ab"]：包含子串 "a" 但元素不是 "a"，不能命中
    rows = run(db, [{"$match": {"tags": {"$all": ["a"]}}}])
    assert len(rows) == 1
    assert rows[0][1] == "Alice"


# --------------------------------------------------------------------------- #
# 空逻辑数组语义
# --------------------------------------------------------------------------- #
def test_empty_logical_arrays():
    n_or = norm(conv([{"$match": {"$or": []}}], "users")[0])
    n_nor = norm(conv([{"$match": {"$nor": []}}], "users")[0])
    n_and = norm(conv([{"$match": {"$and": []}}], "users")[0])
    assert "1=0" in n_or
    assert "1=1" in n_nor
    assert "1=1" in n_and


# --------------------------------------------------------------------------- #
# CLI：警告输出与 --strict
# --------------------------------------------------------------------------- #
def _run_cli(*extra):
    return subprocess.run(
        [sys.executable, "-m", "mongo_2_sql.main", "-p", '[{"$unwind": "$tags"}]',
         "-c", "users", "-d", "mysql", *extra],
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )


def test_cli_warning_on_stderr_and_zero_exit():
    r = _run_cli()
    assert r.returncode == 0
    assert "Warning:" in r.stderr
    # 警告不得混入 SQL 主输出
    assert "Warning:" not in r.stdout


def test_cli_strict_exits_nonzero_on_warnings():
    r = _run_cli("--strict")
    assert r.returncode == 1


def test_cli_injection_collection_name():
    # 集合名（表名）含注入串时必须被安全引用，不产生多条语句
    r = subprocess.run(
        [sys.executable, "-m", "mongo_2_sql.main", "-p", "[]",
         "-c", "users; DROP TABLE users--", "-d", "sqlite"],
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert r.returncode == 0
    # 表名必须被整体引用为单个标识符（注入串只是标识符内部的字面文本）
    assert 'FROM "users; DROP TABLE users--" AS t' in norm(r.stdout)


if __name__ == "__main__":
    import sys

    import pytest

    sys.exit(pytest.main([__file__, "-q"]))
