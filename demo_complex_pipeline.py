"""
演示：一个复杂的 MongoDB 聚合管道 → 三种方言 SQL (SQLite / MySQL / PostgreSQL) + 最终执行结果。

覆盖的算子 / 方言差异点：
  - $unwind 基表 JSON 数组（SQLite 原生 JSON_EACH；MySQL/PG 回退 + 警告）
  - $match + $type（TYPEOF / REGEXP / pg_typeof 三方各异）
  - $addFields + $switch（CASE WHEN，三方一致）
  - $lookup（LEFT JOIN，三方结构一致）
  - $group + $sum/$avg（标准聚合，一致）
  - $project + $concat / $toString / $substr / $trim（|| vs CONCAT、TEXT vs CHAR、
    SUBSTR vs SUBSTRING、TRIM(x,c) vs TRIM(BOTH c FROM x)）
  - $sort + $limit（一致）

运行：
    .venv/Scripts/python.exe demo_complex_pipeline.py
"""

from __future__ import annotations

import json
import sqlite3

from mongo_2_sql.converter import convert_mongo_pipeline_to_sql as conv

DIALECTS = ("sqlite", "mysql", "postgresql")

# 复杂 pipeline：unwind → match(含 $type) → addFields($switch) → lookup
#              → group($sum/$avg) → project(多方言字符串函数) → sort → limit
PIPELINE: list[dict] = [
    {"$unwind": "$tags"},
    {"$match": {"age": {"$gte": 18}, "name": {"$type": "string"}}},
    {"$addFields": {"grade": {"$switch": {
        "branches": [{"case": {"$gte": ["$score", 90]}, "then": "A"}],
        "default": "B"}}}},
    {"$lookup": {"from": "orders", "localField": "_id",
                 "foreignField": "cid", "as": "o"}},
    {"$group": {"_id": "$grade", "n": {"$sum": 1},
                "avgScore": {"$avg": "$score"}}},
    {"$project": {
        "_id": 1, "n": 1, "avgScore": 1,
        "label": {"$concat": ["grade-", "$_id"]},
        "preview": {"$substr": [{"$toString": "$avgScore"}, 0, 4]},
        "trimmedId": {"$trim": {"input": "$_id", "chars": " "}},
    }},
    {"$sort": {"avgScore": -1}},
    {"$limit": 5},
]

COLLECTION = "users"


def build_db() -> sqlite3.Connection:
    """构造内存 SQLite 数据库（参考执行引擎），数据结构与测试 fixture 对齐。"""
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
    # 注意：orders 与 users 保持 1:1 —— 简单 $lookup（等值 JOIN）会把匹配行摊平，
    # 一个用户多条订单时行数会相乘（与 MongoDB "匹配文档存入数组" 语义不同）。
    # 多对多场景请使用 pipeline 形式 $lookup 或预先聚合（见审计文档路线图）。
    conn.executemany(
        "INSERT INTO orders VALUES (?,?,?)",
        [(1, 1, 100), (2, 3, 20)],
    )
    conn.commit()
    return conn


def main() -> None:
    print("=" * 72)
    print("MongoDB Aggregation Pipeline (complex demo)")
    print("=" * 72)
    print(json.dumps(PIPELINE, indent=2, ensure_ascii=False))

    results: dict[str, tuple[str, dict]] = {}
    for dialect in DIALECTS:
        sql, meta = conv(PIPELINE, COLLECTION, dialect=dialect)
        results[dialect] = (sql, meta)
        print("\n" + "=" * 72)
        print(f"[{dialect.upper()}] GENERATED SQL")
        print("=" * 72)
        print(sql)
        if meta.get("warnings"):
            print("\n[WARNINGS]")
            for w in meta["warnings"]:
                print(f"  - {w}")

    # 用 SQLite 真实引擎执行生成的 SQL（参考引擎）
    print("\n" + "=" * 72)
    print("[SQLITE] EXECUTE RESULT (reference engine)")
    print("=" * 72)
    db = build_db()
    sql, _ = results["sqlite"]
    cur = db.execute(sql)
    cols = [d[0] for d in cur.description]
    rows = cur.fetchall()
    print(" | ".join(cols))
    print("-" * 72)
    for r in rows:
        print(" | ".join(str(v) for v in r))
    print(f"\n=> {len(rows)} row(s)")

    # 校验参考执行结果（按 avgScore 降序）：
    # u1(30y, 95, 4 tags) -> grade A x4；u3(41y, 72, 2 tags) -> grade B x2；u2 被 $match 过滤
    # $toString(95.0) -> '95.0'（浮点保留 .0），substr(..., 0, 4) 截取前 4 字符
    expected = [
        ("A", 4, 95.0, "grade-A", "95.0", "A"),
        ("B", 2, 72.0, "grade-B", "72.0", "B"),
    ]
    assert len(rows) == len(expected), f"expected {len(expected)} rows, got {len(rows)}"
    for exp, got in zip(expected, rows):
        assert exp[0] == got[0] and exp[1] == got[1], f"{exp} != {got}"
        assert abs(exp[2] - got[2]) < 1e-9, f"{exp} != {got}"
        assert exp[3] == got[3] and exp[4] == got[4] and exp[5] == got[5], f"{exp} != {got}"
    print("=> result verified OK")


if __name__ == "__main__":
    main()
