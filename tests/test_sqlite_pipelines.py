r"""
SQLite 方言 pipeline 转换测试（golden SQL + SQLite 真实执行）。

本文件与 tests/test_mysql_pipelines.py / tests/test_postgres_pipelines.py 使用
**同一** 共享套件（tests/pipeline_suite.py 中的 PIPELINES 与 create_test_db()），
三方言脚本结构同构（import/norm/golden 机制/parametrize 一致），差异仅为
DIALECT 常量与本文件的 SQLite 真实执行段（其余两方言无本地引擎，不执行）。

三方言 golden 机制统一约定：
- 生成/重生成：PIPGEN=1 时覆盖写入 golden（norm 后单行 SQL + 末尾换行）；
- 校验（默认）：golden 文件缺失直接 fail（不自动写入），存在则 norm 后断言相等。

每条 case 做三件事：
1. 转换：convert_mongo_pipeline_to_sql(case.pipeline, case.collection,
   dialect=DIALECT) 不得抛异常，且 meta 无错误（errors 为空；warnings 允许非空）。
2. golden 对比：golden 文件为 tests/golden/sqlite/<name>.sql（按方言分目录）。
   比较前用 norm() 折叠双方空白（re.sub(r'\s+',' ')）。
   - PIPGEN=1 时：覆盖写入 golden，该 case 跳过后续断言；
   - 正常模式：golden 缺失直接 fail（不自动写入），否则断言转换 SQL 与
     golden 相等（与 mysql/pg 文件同一约定）。
3. 真实执行：在 create_test_db() 内存参考库上执行生成的 SQL，按套件约定校验
   expected_rows：
   - None：不校验内容（只验证 SQL 可执行）；
   - (n,)（单元素 int 元组）：只断言结果行数等于 n；
   - 其余（行元组的元组）：rows == [tuple(r) for r in expected_rows] 严格相等。

重新生成 golden：
    PIPGEN=1 .venv/Scripts/python.exe -m pytest tests/test_sqlite_pipelines.py -q
"""

import os
import re
from pathlib import Path

import pytest
from pipeline_suite import PIPELINES, create_test_db

from mongo_2_sql import convert_mongo_pipeline_to_sql

DIALECT = "sqlite"

GOLDEN_DIR = Path(__file__).resolve().parent / "golden" / DIALECT

PIPGEN = os.environ.get("PIPGEN") == "1"


# 三方言专项：$stdDevPop/$stdDevSamp 共用管道（不进 PIPELINES，不参与 golden）
STDDEV_POP_PIPELINE = [{"$group": {"_id": "$category", "sd": {"$stdDevPop": "$score"}}}]
STDDEV_SAMP_PIPELINE = [{"$group": {"_id": "$category", "sd": {"$stdDevSamp": "$score"}}}]

def norm(sql: str) -> str:
    """折叠所有连续空白为单个空格并去掉首尾空白，用于 golden 比较。"""
    return re.sub(r"\s+", " ", sql).strip()


def check_expected_rows(case, rows: list) -> None:
    """按 pipeline_suite 约定校验 expected_rows。"""
    expected = case.expected_rows
    if expected is None:
        return  # 只验证 SQL 可执行，不校验内容
    if len(expected) == 1 and isinstance(expected[0], int):
        assert len(rows) == expected[0], (
            f"expected {expected[0]} row(s), got {len(rows)}: {rows!r}"
        )
        return
    assert rows == [tuple(r) for r in expected], (
        f"row mismatch\nexpected: {[tuple(r) for r in expected]}\nactual:   {rows!r}"
    )


@pytest.mark.parametrize("case", PIPELINES, ids=[c.name for c in PIPELINES])
def test_pipeline(case):
    # 1) 转换：不得抛异常，meta 无错误
    sql, meta = convert_mongo_pipeline_to_sql(
        case.pipeline, case.collection, dialect=DIALECT
    )
    assert not meta.get("errors"), (
        f"{case.name}: conversion errors: {meta.get('errors')}"
    )

    # 2) golden 对比（norm 后比较；PIPGEN=1 重生成；缺失 golden 直接 fail）
    golden_path = GOLDEN_DIR / f"{case.name}.sql"
    actual_norm = norm(sql)
    if PIPGEN:
        golden_path.parent.mkdir(parents=True, exist_ok=True)
        golden_path.write_text(actual_norm + "\n", encoding="utf-8")
        pytest.skip(f"{case.name}: PIPGEN=1 golden regenerated")
    if not golden_path.exists():
        pytest.fail(
            f"golden 文件缺失: {golden_path}（先运行 PIPGEN=1 生成：\n"
            "PIPGEN=1 .venv/Scripts/python.exe -m pytest tests/test_sqlite_pipelines.py -q"
        )
    expected_norm = norm(golden_path.read_text(encoding="utf-8"))
    assert actual_norm == expected_norm, (
        f"golden mismatch for {case.name}:\n"
        f"expected: {expected_norm}\nactual:   {actual_norm}"
    )

    # 3) SQLite 真实执行 + expected_rows 校验
    db = create_test_db()
    try:
        rows = db.execute(sql).fetchall()
    finally:
        db.close()
    check_expected_rows(case, rows)


def test_stddev_pop():
    """$stdDevPop 三方言专项（共用管道，不进 PIPELINES，不产生 golden）。

    SQLite 方言 std_dev 未实现（dialects/base.py 抛 NotImplementedError，
    stages/group/expr.py 转 ValueError，PipelineRuntime 收集后由
    convert_mongo_pipeline_to_sql 抛 RuntimeError），错误信息提及
    $stdDevPop（no deterministic SQL equivalent）。
    """
    with pytest.raises(RuntimeError, match="stdDev"):
        convert_mongo_pipeline_to_sql(STDDEV_POP_PIPELINE, "users", dialect=DIALECT)


def test_stddev_samp():
    """$stdDevSamp 三方言专项：与 $stdDevPop 相同路径，SQLite 亦抛 RuntimeError。"""
    with pytest.raises(RuntimeError, match="stdDev"):
        convert_mongo_pipeline_to_sql(STDDEV_SAMP_PIPELINE, "users", dialect=DIALECT)


if __name__ == "__main__":
    import sys

    import pytest

    sys.exit(pytest.main([__file__, "-q"]))
