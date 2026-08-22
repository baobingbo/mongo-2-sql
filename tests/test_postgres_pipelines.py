"""
PostgreSQL 方言 pipeline 转换测试（三方言同构套件成员之一）。

三方言同构
----------
本文件与 tests/test_sqlite_pipelines.py / tests/test_mysql_pipelines.py
结构完全同构：相同 import 结构、相同 norm 函数、相同 golden 机制、相同
parametrize，唯一差异是 DIALECT = 'postgresql'（方言注册表名称；别名
'postgres' / 'pg' 亦合法）以及不做真实执行。三方言对
pipeline_suite.PIPELINES 中逐字相同的 pipeline 列表做转换，各自生成
tests/golden/<dialect>/<name>.sql（本文件为 tests/golden/postgres/），
可横向 diff 对比方言差异。

为什么 PostgreSQL 不做真实执行
------------------------------
本环境没有可用的本地 PostgreSQL 引擎（与 MySQL 相同），因此本文件只做
转换 + golden 结构断言：
- 逐 case 断言 convert_mongo_pipeline_to_sql 不抛异常；
- 逐 case 断言生成 SQL 与 golden 文件（norm 后单行）一致；
- 逐 case 断言 meta['warnings'] 符合预期（见下方集合定义）。

warnings 约定
-------------
- UNWIND_FALLBACK_CASES：$unwind 阶段依赖 JSON 数组展开（json_each），
  PostgreSQL 方言未实现（src/mongo_2_sql/dialects/base.py 的 json_each
  抛 NotImplementedError），回退 SQLite 风格 SQL 并由
  src/mongo_2_sql/stages/unwind/stage.py 追加含 '$unwind' 的警告 →
  断言 warnings 非空且至少一条包含 '$unwind'（三种 $unwind 形式均走
  同一条回退路径）。
- JSON_FALLBACK_CASES：match_size 的 $size 走 dialect_json 回退
  （src/mongo_2_sql/core/expr_parser_base.py：PostgreSQL 未实现
  json_array_length，回退 JSON_ARRAY_LENGTH 并警告）→ 断言 warnings
  非空且至少一条包含 'JSON/array'。这是唯一一条非 $unwind 的回退
  case：$all（jsonb @>）与 $push/$addToSet（jsonb_agg）在 PostgreSQL
  下已实现（src/mongo_2_sql/dialects/postgres.py），不产生警告。
- JSON_ARRAY_EXPR_CASES：投影级数组算子 $slice / $arrayElemAt /
  $isArray / $concatArrays 依赖 json_each / json_extract / json_valid /
  json_type，PostgreSQL 未实现（src/mongo_2_sql/dialects/base.py 抛
  NotImplementedError）→ 回退 SQLite 风格 SQL 并产生 'JSON/array'
  警告 → 断言 warnings 非空且至少一条包含 'JSON/array'。
- 其余 case：断言 warnings 为空。若出现未预期 warning，须先读
  src/mongo_2_sql/stages 确认是否预期回退，再调整本集合并写明原因。

golden 机制
-----------
- 生成/重生成：PIPGEN=1 .venv/Scripts/python.exe -m pytest tests/test_postgres_pipelines.py -q
- 校验（默认）：norm 后与 golden 单行内容严格相等。
"""

import os
import re
from pathlib import Path

import pytest
from pipeline_suite import PIPELINES

from mongo_2_sql import convert_mongo_pipeline_to_sql

DIALECT = "postgresql"

GOLDEN_DIR = Path(__file__).resolve().parent / "golden" / "postgres"

PIPGEN = os.environ.get("PIPGEN") == "1"

# $unwind 类：PostgreSQL 未实现 JSON 数组展开，回退 SQLite 风格 + '$unwind' 警告
UNWIND_FALLBACK_CASES = frozenset(
    {"unwind_simple", "unwind_preserve", "unwind_include_index"}
)

# JSON/数组算子类：PostgreSQL 未实现 json_array_length，$size 回退 + 'JSON/array' 警告
JSON_FALLBACK_CASES = frozenset({"match_size"})

# 投影级数组算子：$slice/$arrayElemAt/$isArray/$concatArrays 依赖
# json_each/json_extract/json_valid/json_type，PostgreSQL 未实现 → 回退 + 警告
JSON_ARRAY_EXPR_CASES = frozenset(
    {"project_array_slice", "project_array_elem_isarray", "project_concat_arrays"}
)


# 三方言专项：$stdDevPop/$stdDevSamp 共用管道（不进 PIPELINES，不参与 golden）
STDDEV_POP_PIPELINE = [{"$group": {"_id": "$category", "sd": {"$stdDevPop": "$score"}}}]
STDDEV_SAMP_PIPELINE = [{"$group": {"_id": "$category", "sd": {"$stdDevSamp": "$score"}}}]

def norm(sql: str) -> str:
    """折叠所有空白为单空格并去首尾，得到 golden 用的单行规范形式。"""
    return re.sub(r"\s+", " ", sql).strip()


def golden_path(case) -> Path:
    return GOLDEN_DIR / f"{case.name}.sql"


@pytest.mark.parametrize("case", PIPELINES, ids=[c.name for c in PIPELINES])
def test_convert_golden(case):
    """转换不抛异常，且生成 SQL（norm 后单行）与 golden 一致。"""
    sql, meta = convert_mongo_pipeline_to_sql(case.pipeline, case.collection, dialect=DIALECT)
    assert meta["dialect"] == DIALECT
    sql_norm = norm(sql)
    assert sql_norm, f"[{case.name}] 生成的 SQL 为空"

    path = golden_path(case)
    if PIPGEN:
        GOLDEN_DIR.mkdir(parents=True, exist_ok=True)
        path.write_text(sql_norm + "\n", encoding="utf-8")
        return
    if not path.exists():
        pytest.fail(
            f"golden 文件缺失: {path}（先运行 PIPGEN=1 生成：\n"
            "PIPGEN=1 .venv/Scripts/python.exe -m pytest tests/test_postgres_pipelines.py -q"
        )
    expected = path.read_text(encoding="utf-8").strip()
    assert sql_norm == expected, (
        f"golden 不匹配: {path}\n 期望: {expected}\n 实际: {sql_norm}"
    )


@pytest.mark.parametrize("case", PIPELINES, ids=[c.name for c in PIPELINES])
def test_warnings(case):
    """meta['warnings'] 符合方言回退预期（见模块 docstring 的 warnings 约定）。"""
    _, meta = convert_mongo_pipeline_to_sql(case.pipeline, case.collection, dialect=DIALECT)
    warnings = meta.get("warnings") or []

    if case.name in UNWIND_FALLBACK_CASES:
        assert warnings, f"[{case.name}] 预期 $unwind 回退警告，实际 warnings 为空"
        assert any("$unwind" in w for w in warnings), (
            f"[{case.name}] 预期含 '$unwind' 的警告，实际: {warnings}"
        )
    elif case.name in JSON_FALLBACK_CASES or case.name in JSON_ARRAY_EXPR_CASES:
        assert warnings, (
            f"[{case.name}] 预期 JSON/数组算子回退警告，实际 warnings 为空"
        )
        assert any("JSON/array" in w for w in warnings), (
            f"[{case.name}] 预期含 'JSON/array' 的警告，实际: {warnings}"
        )
    else:
        assert warnings == [], f"[{case.name}] 预期无警告，实际: {warnings}"


def test_stddev_pop():
    """$stdDevPop 三方言专项（共用管道，不进 PIPELINES，不产生 golden）。

    PostgreSQL 实现 std_dev（dialects/postgres.py）：实际生成片段为
    STDDEV_POP(t.score)（std_dev 返回 STDDEV_POP/STDDEV_SAMP，而非
    通用 STDDEV()）。
    """
    sql, meta = convert_mongo_pipeline_to_sql(STDDEV_POP_PIPELINE, "users", dialect=DIALECT)
    assert meta["dialect"] == DIALECT
    assert "STDDEV_POP(t.score)" in norm(sql)


def test_stddev_samp():
    """$stdDevSamp 三方言专项：实际生成片段为 STDDEV_SAMP(t.score)。"""
    sql, meta = convert_mongo_pipeline_to_sql(STDDEV_SAMP_PIPELINE, "users", dialect=DIALECT)
    assert meta["dialect"] == DIALECT
    assert "STDDEV_SAMP(t.score)" in norm(sql)


if __name__ == "__main__":
    import sys

    import pytest

    sys.exit(pytest.main([__file__, "-q"]))
