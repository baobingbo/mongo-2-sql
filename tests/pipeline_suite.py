"""
共享 MongoDB 聚合管道测试套件（SQLite / MySQL / PostgreSQL 三方言共用）。

目的
----
本模块为三个方言转换测试脚本提供**完全相同**的 pipeline 用例列表
（PIPELINES）与固定的 SQLite 参考数据库（create_test_db()）。
三个方言必须对同一份 pipeline 列表做转换，才能横向对比各自生成的
golden SQL；SQLite 作为唯一可用的参考引擎，额外做真实执行验证。

三方言共用约定
--------------
- PIPELINES 中每条 PipelineCase 的 pipeline 列表在三方言下逐字相同，
  不得在方言脚本里改写用例内容。
- 每条 case 在三方言下调用 convert_mongo_pipeline_to_sql(pipeline,
  collection, dialect) 均不得抛异常（meta['warnings'] 允许非空，如
  MySQL/PostgreSQL 的 JSON/数组算子回退警告）。
- case 的 name 为 snake_case 唯一名，将用作 golden 文件名 "<name>.sql"
  与 pytest 参数化 id。

expected_rows 约定
------------------
- None：只验证 SQLite 方言 SQL 可执行，不校验内容。
- (n,)（单元素元组）：只校验执行结果的**行数**等于 n（用于 $push/
  $addToSet 等 JSON 数组内容行序不确定的 case）。
- 其余（元组的元组）：与 SQLite 参考引擎 fetchall() 的完整结果**严格相等**
  （数字保持 sqlite 实际返回的 int/float 类型）。

如何新增 case
------------
1. 在 PIPELINES 末尾追加一个 PipelineCase（name 不得重复）；
2. pipeline 只使用当前代码实际支持的语法（参见 src/mongo_2_sql/stages/），
   含 $push/$addToSet 的 case 要么保证结果确定性，要么用 (n,) 只校验行数；
3. 用 SQLite 方言真实执行该 pipeline，把 fetchall() 结果原样填入
   expected_rows（禁止手写猜测）。
"""

import sqlite3
from dataclasses import dataclass

__all__ = ["PIPELINES", "PipelineCase", "create_test_db"]


@dataclass(frozen=True)
class PipelineCase:
    """单条三方言共享的 pipeline 测试用例。

    Attributes:
        name: snake_case 唯一名；用作 golden 文件名 <name>.sql 与 pytest 参数 id。
        pipeline: MongoDB 聚合管道阶段列表（三方言共用，顺序即执行顺序）。
        collection: 源表（集合）名，默认 'users'。
        expected_rows: SQLite 参考引擎真实执行后 fetchall() 的完整行
            （tuple of tuples，数字用 sqlite 实际返回的 int/float）；
            None 表示只验证 SQL 可执行不校验内容；
            单元素元组 (n,) 表示只校验行数等于 n。
        note: 一句话中文说明本 case 的覆盖点。
    """

    name: str
    pipeline: list
    collection: str = "users"
    expected_rows: tuple | None = None
    note: str = ""


# --------------------------------------------------------------------------- #
# 固定测试数据（users 覆盖：score NULL / tags NULL / tags '[]' /
# tags 含 'ab' 子串陷阱 / 单引号名 O'Brien / Unicode 名 张伟）
# --------------------------------------------------------------------------- #
USERS = (
    (1, "Alice", 25, 90, "alpha", '["a","b"]', 1),
    (2, "O'Brien", 18, None, "beta", '["ab","c"]', 2),
    (3, "张伟", 30, 70, "alpha", "[]", 3),
    (4, "Bob", 22, 80, "gamma", None, 4),
    (5, "Carol", 28, 60, "beta", '["a","ab","x"]', 5),
    (6, "Dave", 17, 55, "gamma", '["x"]', 6),
)

# 与 users 1:1（简单 $lookup 语义：users._id = orders.cid）
# order_date 为 ISO 日期文本，供日期类算子（$year/$month/.../$dateToString）使用
ORDERS = (
    (1, 1, 100, "2024-01-15 10:30:45"),
    (2, 2, 250, "2024-03-22 08:00:00"),
    (3, 3, 300, "2024-07-04 23:59:59"),
    (4, 4, 200, "2024-11-30 12:15:30"),
    (5, 5, 150, "2024-05-08 09:45:10"),
    (6, 6, 50, "2024-12-25 00:00:01"),
)


def create_test_db() -> sqlite3.Connection:
    """创建内存 SQLite 参考数据库（固定 schema 与数据，三方言脚本共用）。

    表结构:
        users(_id INTEGER, name TEXT, age INT, score INT,
              category TEXT, tags TEXT, "order" INTEGER)
        orders(_id INTEGER, cid INTEGER, amt INT, order_date TEXT)
        （order_date 为 ISO 日期文本，供日期类算子使用）

    Returns:
        已建好 users / orders 两张表的 sqlite3.Connection（:memory:）。
    """
    conn = sqlite3.connect(":memory:")
    conn.execute(
        'CREATE TABLE users(_id INTEGER, name TEXT, age INT, score INT, '
        'category TEXT, tags TEXT, "order" INTEGER)'
    )
    conn.executemany("INSERT INTO users VALUES (?, ?, ?, ?, ?, ?, ?)", USERS)
    conn.execute(
        "CREATE TABLE orders(_id INTEGER, cid INTEGER, amt INT, order_date TEXT)"
    )
    conn.executemany("INSERT INTO orders VALUES (?, ?, ?, ?)", ORDERS)
    conn.commit()
    return conn


# --------------------------------------------------------------------------- #
# 共享 pipeline 用例（list 顺序即执行顺序；name 唯一，snake_case）。
# 注意：$stdDevPop / $stdDevSamp 未收录 —— SQLite 方言下 std_dev 未实现、
# 转换会抛 ValueError，不满足"三方言均不抛异常"的共用前提；如需覆盖请
# 在 MySQL / PostgreSQL 方言脚本中单独补充。
# --------------------------------------------------------------------------- #
PIPELINES: list[PipelineCase] = [
    # ============================ $match ================================ #
    PipelineCase(
        name="match_eq",
        pipeline=[{"$match": {"name": "Alice"}}],
        note="$match 等值（=）",
        expected_rows=(
            (1, 'Alice', 25, 90, 'alpha', '["a","b"]', 1),
        ),
    ),
    PipelineCase(
        name="match_gte",
        pipeline=[{"$match": {"age": {"$gte": 25}}}],
        note="$match $gte",
        expected_rows=(
            (1, 'Alice', 25, 90, 'alpha', '["a","b"]', 1),
            (3, '张伟', 30, 70, 'alpha', '[]', 3),
            (5, 'Carol', 28, 60, 'beta', '["a","ab","x"]', 5),
        ),
    ),
    PipelineCase(
        name="match_lt",
        pipeline=[{"$match": {"age": {"$lt": 19}}}],
        note="$match $lt",
        expected_rows=(
            (2, "O'Brien", 18, None, 'beta', '["ab","c"]', 2),
            (6, 'Dave', 17, 55, 'gamma', '["x"]', 6),
        ),
    ),
    PipelineCase(
        name="match_lte",
        pipeline=[{"$match": {"score": {"$lte": 70}}}],
        note="$match $lte（score NULL 行按三值逻辑被排除）",
        expected_rows=(
            (3, '张伟', 30, 70, 'alpha', '[]', 3),
            (5, 'Carol', 28, 60, 'beta', '["a","ab","x"]', 5),
            (6, 'Dave', 17, 55, 'gamma', '["x"]', 6),
        ),
    ),
    PipelineCase(
        name="match_ne",
        pipeline=[{"$match": {"category": {"$ne": "alpha"}}}],
        note="$match $ne",
        expected_rows=(
            (2, "O'Brien", 18, None, 'beta', '["ab","c"]', 2),
            (4, 'Bob', 22, 80, 'gamma', None, 4),
            (5, 'Carol', 28, 60, 'beta', '["a","ab","x"]', 5),
            (6, 'Dave', 17, 55, 'gamma', '["x"]', 6),
        ),
    ),
    PipelineCase(
        name="match_in",
        pipeline=[{"$match": {"_id": {"$in": [2, 4, 6]}}}],
        note="$match $in",
        expected_rows=(
            (2, "O'Brien", 18, None, 'beta', '["ab","c"]', 2),
            (4, 'Bob', 22, 80, 'gamma', None, 4),
            (6, 'Dave', 17, 55, 'gamma', '["x"]', 6),
        ),
    ),
    PipelineCase(
        name="match_nin",
        pipeline=[{"$match": {"category": {"$nin": ["beta"]}}}],
        note="$match $nin",
        expected_rows=(
            (1, 'Alice', 25, 90, 'alpha', '["a","b"]', 1),
            (3, '张伟', 30, 70, 'alpha', '[]', 3),
            (4, 'Bob', 22, 80, 'gamma', None, 4),
            (6, 'Dave', 17, 55, 'gamma', '["x"]', 6),
        ),
    ),
    PipelineCase(
        name="match_and",
        pipeline=[{"$match": {"$and": [{"age": {"$gte": 20}}, {"category": "alpha"}]}}],
        note="$match $and",
        expected_rows=(
            (1, 'Alice', 25, 90, 'alpha', '["a","b"]', 1),
            (3, '张伟', 30, 70, 'alpha', '[]', 3),
        ),
    ),
    PipelineCase(
        name="match_or",
        pipeline=[{"$match": {"$or": [{"age": {"$lt": 19}}, {"score": {"$gte": 90}}]}}],
        note="$match $or",
        expected_rows=(
            (1, 'Alice', 25, 90, 'alpha', '["a","b"]', 1),
            (2, "O'Brien", 18, None, 'beta', '["ab","c"]', 2),
            (6, 'Dave', 17, 55, 'gamma', '["x"]', 6),
        ),
    ),
    PipelineCase(
        name="match_nor",
        pipeline=[{"$match": {"$nor": [{"age": {"$lt": 19}}, {"score": {"$gte": 90}}]}}],
        note="$match $nor",
        expected_rows=(
            (3, '张伟', 30, 70, 'alpha', '[]', 3),
            (4, 'Bob', 22, 80, 'gamma', None, 4),
            (5, 'Carol', 28, 60, 'beta', '["a","ab","x"]', 5),
        ),
    ),
    PipelineCase(
        name="match_not",
        pipeline=[{"$match": {"age": {"$not": {"$lt": 20}}}}],
        note="$match 操作符形式 $not（字段上下文）",
        expected_rows=(
            (1, 'Alice', 25, 90, 'alpha', '["a","b"]', 1),
            (3, '张伟', 30, 70, 'alpha', '[]', 3),
            (4, 'Bob', 22, 80, 'gamma', None, 4),
            (5, 'Carol', 28, 60, 'beta', '["a","ab","x"]', 5),
        ),
    ),
    PipelineCase(
        name="match_regex_i",
        pipeline=[{"$match": {"name": {"$regex": "^o", "$options": "i"}}}],
        note="$match $regex 带 $options 'i'（LIKE + LOWER + ESCAPE）",
        expected_rows=(
            (2, "O'Brien", 18, None, 'beta', '["ab","c"]', 2),
        ),
    ),
    PipelineCase(
        name="match_null_literal",
        pipeline=[{"$match": {"score": None}}],
        note="$match null 字面量（IS NULL）",
        expected_rows=(
            (2, "O'Brien", 18, None, 'beta', '["ab","c"]', 2),
        ),
    ),
    PipelineCase(
        name="match_ne_null",
        pipeline=[{"$match": {"tags": {"$ne": None}}}],
        note="$match $ne null（IS NOT NULL）",
        expected_rows=(
            (1, 'Alice', 25, 90, 'alpha', '["a","b"]', 1),
            (2, "O'Brien", 18, None, 'beta', '["ab","c"]', 2),
            (3, '张伟', 30, 70, 'alpha', '[]', 3),
            (5, 'Carol', 28, 60, 'beta', '["a","ab","x"]', 5),
            (6, 'Dave', 17, 55, 'gamma', '["x"]', 6),
        ),
    ),
    PipelineCase(
        name="match_size",
        pipeline=[{"$match": {"tags": {"$size": 2}}}],
        note="$match $size（JSON 数组长度）",
        expected_rows=(
            (1, 'Alice', 25, 90, 'alpha', '["a","b"]', 1),
            (2, "O'Brien", 18, None, 'beta', '["ab","c"]', 2),
        ),
    ),
    PipelineCase(
        name="match_all",
        pipeline=[{"$match": {"tags": {"$all": ["a"]}}}],
        note="$match $all（元素级匹配，'ab' 行不得子串误命中）",
        expected_rows=(
            (1, 'Alice', 25, 90, 'alpha', '["a","b"]', 1),
            (5, 'Carol', 28, 60, 'beta', '["a","ab","x"]', 5),
        ),
    ),
    PipelineCase(
        name="match_type",
        pipeline=[{"$match": {"score": {"$type": "number"}}}],
        note="$match $type（三方言 TYPEOF/REGEXP/pg_typeof 差异）",
        expected_rows=(
            (1, 'Alice', 25, 90, 'alpha', '["a","b"]', 1),
            (3, '张伟', 30, 70, 'alpha', '[]', 3),
            (4, 'Bob', 22, 80, 'gamma', None, 4),
            (5, 'Carol', 28, 60, 'beta', '["a","ab","x"]', 5),
            (6, 'Dave', 17, 55, 'gamma', '["x"]', 6),
        ),
    ),
    # ============================ $project ============================== #
    PipelineCase(
        name="project_inclusion",
        pipeline=[{"$project": {"name": 1, "age": 1}}],
        note="$project 包含投影（1）",
        expected_rows=(
            ('Alice', 25),
            ("O'Brien", 18),
            ('张伟', 30),
            ('Bob', 22),
            ('Carol', 28),
            ('Dave', 17),
        ),
    ),
    PipelineCase(
        name="project_concat",
        pipeline=[{"$project": {"label": {"$concat": ["$name", " says it's hi"]}}}],
        note="$project $concat（字面量含单引号，校验转义）",
        expected_rows=(
            ("Alice says it's hi",),
            ("O'Brien says it's hi",),
            ("张伟 says it's hi",),
            ("Bob says it's hi",),
            ("Carol says it's hi",),
            ("Dave says it's hi",),
        ),
    ),
    PipelineCase(
        name="project_substr",
        pipeline=[{"$project": {"s": {"$substr": ["$name", 0, 3]}}}],
        note="$project $substr（0-based 转 1-based，含 Unicode 名）",
        expected_rows=(
            ('Ali',),
            ("O'B",),
            ('张伟',),
            ('Bob',),
            ('Car',),
            ('Dav',),
        ),
    ),
    PipelineCase(
        name="project_trim",
        pipeline=[{"$project": {"n": {"$trim": {"input": "$name", "chars": " "}}}}],
        note="$project $trim 带 chars（三方言 TRIM 语法差异）",
        expected_rows=(
            ('Alice',),
            ("O'Brien",),
            ('张伟',),
            ('Bob',),
            ('Carol',),
            ('Dave',),
        ),
    ),
    PipelineCase(
        name="project_tostring",
        pipeline=[{"$project": {"s": {"$toString": "$age"}}}],
        note="$project $toString（CAST AS TEXT/CHAR 差异）",
        expected_rows=(
            ('25',),
            ('18',),
            ('30',),
            ('22',),
            ('28',),
            ('17',),
        ),
    ),
    PipelineCase(
        name="project_switch",
        pipeline=[
            {
                "$project": {
                    "tier": {
                        "$switch": {
                            "branches": [
                                {"case": {"$gte": ["$score", 90]}, "then": "A"},
                                {"case": {"$gte": ["$score", 60]}, "then": "B"},
                            ],
                            "default": "C",
                        }
                    }
                }
            }
        ],
        note="$project $switch（多分支 + default，NULL 落入 default）",
        expected_rows=(
            ('A',),
            ('C',),
            ('B',),
            ('B',),
            ('B',),
            ('C',),
        ),
    ),
    PipelineCase(
        name="project_arithmetic",
        pipeline=[
            {
                "$project": {
                    "x": {"$add": ["$age", 10]},
                    "y": {"$subtract": ["$score", 1]},
                    "z": {"$multiply": ["$age", 2]},
                    "w": {"$divide": ["$score", 2]},
                }
            }
        ],
        note="$project 算术 $add/$subtract/$multiply/$divide（SQLite 浮点除法）",
        expected_rows=(
            (35, 89, 50, 45.0),
            (28, None, 36, None),
            (40, 69, 60, 35.0),
            (32, 79, 44, 40.0),
            (38, 59, 56, 30.0),
            (27, 54, 34, 27.5),
        ),
    ),
    PipelineCase(
        name="project_count_inline",
        pipeline=[{"$project": {"total": {"$count": "$_id"}}}],
        note="$project 投影内 $count（全局 COUNT(*)）",
        expected_rows=(
            (6,),
        ),
    ),
    # ============================ $addFields ============================ #
    PipelineCase(
        name="addfields_combo",
        pipeline=[
            {
                "$addFields": {
                    "band": {
                        "$switch": {
                            "branches": [
                                {"case": {"$gte": ["$score", 90]}, "then": "A"},
                                {"case": {"$gte": ["$score", 60]}, "then": "B"},
                            ],
                            "default": "C",
                        }
                    },
                    "double_score": {"$multiply": ["$score", 2]},
                    "greeting": {"$concat": ["Hi ", "$name"]},
                    "source": {"$literal": "static"},
                }
            }
        ],
        note="$addFields $switch + 算术 + $concat + $literal",
        expected_rows=(
            ('A', 180, 'Hi Alice', 'static', 1, 'Alice', 25, 90, 'alpha', '["a","b"]', 1),
            ('C', None, "Hi O'Brien", 'static', 2, "O'Brien", 18, None, 'beta', '["ab","c"]', 2),
            ('B', 140, 'Hi 张伟', 'static', 3, '张伟', 30, 70, 'alpha', '[]', 3),
            ('B', 160, 'Hi Bob', 'static', 4, 'Bob', 22, 80, 'gamma', None, 4),
            ('B', 120, 'Hi Carol', 'static', 5, 'Carol', 28, 60, 'beta', '["a","ab","x"]', 5),
            ('C', 110, 'Hi Dave', 'static', 6, 'Dave', 17, 55, 'gamma', '["x"]', 6),
        ),
    ),    # ============================ $group ================================ #
    PipelineCase(
        name="group_field_id",
        pipeline=[
            {"$group": {"_id": "$category", "n": {"$sum": 1}, "sum_score": {"$sum": "$score"}}},
            {"$sort": {"_id": 1}},
        ],
        note="$group _id=$field + $sum:1 + $sum:field（后接 $sort 固定行序）",
        expected_rows=(
            ('alpha', 2, 160),
            ('beta', 2, 60),
            ('gamma', 2, 135),
        ),
    ),
    PipelineCase(
        name="group_null_id_global",
        pipeline=[
            {
                "$group": {
                    "_id": None,
                    "total": {"$sum": 1},
                    "avg_score": {"$avg": "$score"},
                    "min_age": {"$min": "$age"},
                    "max_age": {"$max": "$age"},
                }
            }
        ],
        note="$group _id=null 全局分组 + $avg/$min/$max",
        expected_rows=(
            (None, 6, 71.0, 17, 30),
        ),
    ),
    PipelineCase(
        name="group_const_id",
        pipeline=[{"$group": {"_id": "all", "n": {"$sum": 1}, "c": {"$count": "$name"}}}],
        note="$group _id 常量 + $count 累加器",
        expected_rows=(
            ('all', 6, 6),
        ),
    ),
    PipelineCase(
        name="group_push_addtoset",
        pipeline=[
            {"$sort": {"name": 1}},
            {"$group": {"_id": "$category", "names": {"$push": "$name"}, "uniq_scores": {"$addToSet": "$score"}}},
            {"$sort": {"_id": 1}},
        ],
        note="$group $push + $addToSet（前置 $sort 固定组内行序）",
        expected_rows=(
            ('alpha', '["Alice","张伟"]', '[90,70]'),
            ('beta', '["Carol","O\'Brien"]', '[60,null]'),
            ('gamma', '["Bob","Dave"]', '[80,55]'),
        ),
    ),
    PipelineCase(
        name="group_id_expr",
        pipeline=[
            {"$match": {"category": "alpha"}},
            {"$group": {"_id": {"$toUpper": "$category"}, "n": {"$sum": 1}}},
        ],
        note="$group _id 表达式形式（单 $ 键 dict，$toUpper）",
        expected_rows=(
            ('alpha', 2),
        ),
    ),
    # ============================ $sortByCount ========================== #
    PipelineCase(
        name="sortbycount_string",
        pipeline=[
            {"$match": {"score": {"$gte": 70}}},
            {"$sortByCount": "$category"},
        ],
        note="$sortByCount 字符串形式（先 $match 制造计数差异避免平局）",
        expected_rows=(
            ('alpha', 2),
            ('gamma', 1),
        ),
    ),
    PipelineCase(
        name="sortbycount_expr",
        pipeline=[
            {"$match": {"score": {"$gte": 70}}},
            {"$sortByCount": {"$toLower": "$category"}},
        ],
        note="$sortByCount dict 表达式形式（单 $ 键）",
        expected_rows=(
            ('alpha', 2),
            ('gamma', 1),
        ),
    ),
    # ============================ $sort/$limit/$skip ==================== #
    PipelineCase(
        name="sort_multi",
        pipeline=[{"$sort": {"age": -1, "name": 1}}],
        note="$sort 多字段混合方向",
        expected_rows=(
            (3, '张伟', 30, 70, 'alpha', '[]', 3),
            (5, 'Carol', 28, 60, 'beta', '["a","ab","x"]', 5),
            (1, 'Alice', 25, 90, 'alpha', '["a","b"]', 1),
            (4, 'Bob', 22, 80, 'gamma', None, 4),
            (2, "O'Brien", 18, None, 'beta', '["ab","c"]', 2),
            (6, 'Dave', 17, 55, 'gamma', '["x"]', 6),
        ),
    ),
    PipelineCase(
        name="limit_only",
        pipeline=[{"$limit": 3}],
        note="$limit 单独使用",
        expected_rows=(
            (1, 'Alice', 25, 90, 'alpha', '["a","b"]', 1),
            (2, "O'Brien", 18, None, 'beta', '["ab","c"]', 2),
            (3, '张伟', 30, 70, 'alpha', '[]', 3),
        ),
    ),
    PipelineCase(
        name="skip_only",
        pipeline=[{"$skip": 4}],
        note="单独 $skip（三方言 LIMIT/OFFSET 写法差异：SQLite 需 LIMIT -1）",
        expected_rows=(
            (5, 'Carol', 28, 60, 'beta', '["a","ab","x"]', 5),
            (6, 'Dave', 17, 55, 'gamma', '["x"]', 6),
        ),
    ),
    PipelineCase(
        name="limit_skip",
        pipeline=[{"$sort": {"_id": 1}}, {"$skip": 1}, {"$limit": 2}],
        note="$limit + $skip 组合",
        expected_rows=(
            (2, "O'Brien", 18, None, 'beta', '["ab","c"]', 2),
            (3, '张伟', 30, 70, 'alpha', '[]', 3),
        ),
    ),
    PipelineCase(
        name="limit_min",
        pipeline=[{"$sort": {"_id": 1}}, {"$limit": 4}, {"$limit": 2}],
        note="连续两个 $limit 取 min",
        expected_rows=(
            (1, 'Alice', 25, 90, 'alpha', '["a","b"]', 1),
            (2, "O'Brien", 18, None, 'beta', '["ab","c"]', 2),
        ),
    ),
    PipelineCase(
        name="skip_accumulate",
        pipeline=[{"$sort": {"_id": 1}}, {"$skip": 1}, {"$skip": 2}],
        note="连续两个 $skip 累加",
        expected_rows=(
            (4, 'Bob', 22, 80, 'gamma', None, 4),
            (5, 'Carol', 28, 60, 'beta', '["a","ab","x"]', 5),
            (6, 'Dave', 17, 55, 'gamma', '["x"]', 6),
        ),
    ),
    # ============================ $count ================================ #
    PipelineCase(
        name="count_stage",
        pipeline=[{"$match": {"age": {"$gte": 18}}}, {"$count": "total"}],
        note="$count 终结聚合（上游 $match 下沉 CTE 内层）",
        expected_rows=(
            (5,),
        ),
    ),
    # ============================ $lookup =============================== #
    PipelineCase(
        name="lookup_simple",
        pipeline=[
            {"$lookup": {"from": "orders", "localField": "_id", "foreignField": "cid", "as": "orders"}},
            {"$project": {"_id": 1, "name": 1}},
        ],
        note="$lookup 简单等值形式（LEFT JOIN，1:1）",
        expected_rows=(
            (1, 'Alice'),
            (2, "O'Brien"),
            (3, '张伟'),
            (4, 'Bob'),
            (5, 'Carol'),
            (6, 'Dave'),
        ),
    ),
    PipelineCase(
        name="lookup_pipeline_let",
        pipeline=[
            {
                "$lookup": {
                    "from": "orders",
                    "let": {"uid": "$_id"},
                    "pipeline": [{"$match": {"$expr": {"$eq": ["$$uid", "$cid"]}}}],
                    "as": "orders",
                }
            },
            {"$project": {"_id": 1, "name": 1}},
        ],
        note="$lookup pipeline 形式（let + $expr $eq 推导 JOIN ON）",
        expected_rows=(
            (1, 'Alice'),
            (2, "O'Brien"),
            (3, '张伟'),
            (4, 'Bob'),
            (5, 'Carol'),
            (6, 'Dave'),
        ),
    ),
    # ============================ $unwind =============================== #
    PipelineCase(
        name="unwind_simple",
        pipeline=[{"$unwind": "$tags"}],
        note="$unwind 简单形式（CROSS JOIN，NULL/空数组行被丢弃）",
        expected_rows=(
            ('a', 1, 'Alice', 25, 90, 'alpha', '["a","b"]', 1),
            ('b', 1, 'Alice', 25, 90, 'alpha', '["a","b"]', 1),
            ('ab', 2, "O'Brien", 18, None, 'beta', '["ab","c"]', 2),
            ('c', 2, "O'Brien", 18, None, 'beta', '["ab","c"]', 2),
            ('a', 5, 'Carol', 28, 60, 'beta', '["a","ab","x"]', 5),
            ('ab', 5, 'Carol', 28, 60, 'beta', '["a","ab","x"]', 5),
            ('x', 5, 'Carol', 28, 60, 'beta', '["a","ab","x"]', 5),
            ('x', 6, 'Dave', 17, 55, 'gamma', '["x"]', 6),
        ),
    ),
    PipelineCase(
        name="unwind_preserve",
        pipeline=[{"$unwind": {"path": "$tags", "preserveNullAndEmptyArrays": True}}],
        note="$unwind preserveNullAndEmptyArrays（LEFT JOIN 保留 NULL/空数组行）",
        expected_rows=(
            ('a', 1, 'Alice', 25, 90, 'alpha', '["a","b"]', 1),
            ('b', 1, 'Alice', 25, 90, 'alpha', '["a","b"]', 1),
            ('ab', 2, "O'Brien", 18, None, 'beta', '["ab","c"]', 2),
            ('c', 2, "O'Brien", 18, None, 'beta', '["ab","c"]', 2),
            ('[]', 3, '张伟', 30, 70, 'alpha', '[]', 3),
            (None, 4, 'Bob', 22, 80, 'gamma', None, 4),
            ('a', 5, 'Carol', 28, 60, 'beta', '["a","ab","x"]', 5),
            ('ab', 5, 'Carol', 28, 60, 'beta', '["a","ab","x"]', 5),
            ('x', 5, 'Carol', 28, 60, 'beta', '["a","ab","x"]', 5),
            ('x', 6, 'Dave', 17, 55, 'gamma', '["x"]', 6),
        ),
    ),
    PipelineCase(
        name="unwind_include_index",
        pipeline=[{"$unwind": {"path": "$tags", "includeArrayIndex": "idx"}}],
        note="$unwind includeArrayIndex（展开下标列）",
        expected_rows=(
            ('a', 0, 1, 'Alice', 25, 90, 'alpha', '["a","b"]', 1),
            ('b', 1, 1, 'Alice', 25, 90, 'alpha', '["a","b"]', 1),
            ('ab', 0, 2, "O'Brien", 18, None, 'beta', '["ab","c"]', 2),
            ('c', 1, 2, "O'Brien", 18, None, 'beta', '["ab","c"]', 2),
            ('a', 0, 5, 'Carol', 28, 60, 'beta', '["a","ab","x"]', 5),
            ('ab', 1, 5, 'Carol', 28, 60, 'beta', '["a","ab","x"]', 5),
            ('x', 2, 5, 'Carol', 28, 60, 'beta', '["a","ab","x"]', 5),
            ('x', 0, 6, 'Dave', 17, 55, 'gamma', '["x"]', 6),
        ),
    ),
    # ====================== 位置语义 / 保留字 / 转义 ===================== #
    PipelineCase(
        name="position_sort_limit_before_group",
        pipeline=[
            {"$sort": {"age": -1}},
            {"$limit": 4},
            {"$group": {"_id": "$category", "n": {"$sum": 1}, "sum_age": {"$sum": "$age"}}},
            {"$sort": {"_id": 1}},
        ],
        note="位置语义：$sort+$limit 后接 $group（分组前派生表下推）",
        expected_rows=(
            ('alpha', 2, 55),
            ('beta', 1, 28),
            ('gamma', 1, 22),
        ),
    ),
    PipelineCase(
        name="reserved_order_column",
        pipeline=[
            {"$match": {"order": {"$gt": 3}}},
            {"$sort": {"order": -1}},
            {"$project": {"name": 1, "ord": "$order"}},
        ],
        note="保留字列 order 的 $match/$sort/$project（project 用重命名避开未加引号别名）",
        expected_rows=(
            ('Dave', 6),
            ('Carol', 5),
            ('Bob', 4),
        ),
    ),
    PipelineCase(
        name="escape_quote_match",
        pipeline=[
            {"$match": {"name": "O'Brien"}},
            {"$project": {"greet": {"$concat": ["Hi ", "$name", " - it's go time"]}}},
        ],
        note="转义：含单引号字符串的 $match 与 $concat",
        expected_rows=(
            ("Hi O'Brien - it's go time",),
        ),
    ),
    PipelineCase(
        name="project_inclusion_reserved_alias",
        pipeline=[{"$project": {"order": 1, "name": 1}}],
        note="bug 回归：保留字段名包含投影，别名必须智能引用（AS \"order\"）",
        expected_rows=(
            (1, 'Alice'),
            (2, "O'Brien"),
            (3, '张伟'),
            (4, 'Bob'),
            (5, 'Carol'),
            (6, 'Dave'),
        ),
    ),
    PipelineCase(
        name="global_group_after_sort_limit",
        pipeline=[
            {"$sort": {"age": -1}},
            {"$limit": 4},
            {"$group": {"_id": None, "n": {"$sum": 1}, "max_age": {"$max": "$age"}}},
        ],
        note="bug 回归：$group _id:null 全局聚合时上游 $sort/$limit 仍须派生表下推",
        expected_rows=(
            (None, 4, 30),
        ),
    ),
    # ================ t6 扩展：剩余已支持语法 ================ #
    PipelineCase(
        name="match_exists",
        pipeline=[{"$match": {"tags": {"$exists": True}, "score": {"$exists": False}}}],
        note="$match $exists（true=IS NOT NULL / false=IS NULL 双形式）",
        expected_rows=(
            (2, "O'Brien", 18, None, 'beta', '["ab","c"]', 2),
        ),
    ),
    PipelineCase(
        name="project_cond",
        pipeline=[{"$project": {
            "grade": {"$cond": {"if": {"$gte": ["$score", 90]}, "then": "A", "else": "B"}},
            "lvl": {"$cond": [{"$gte": ["$age", 25]}, "senior", "junior"]},
        }}],
        note="$project $cond（dict 形式 if/then/else + 列表形式 [if, then, else]）",
        expected_rows=(
            ('A', 'senior'),
            ('B', 'junior'),
            ('B', 'senior'),
            ('B', 'junior'),
            ('B', 'senior'),
            ('B', 'junior'),
        ),
    ),
    PipelineCase(
        name="project_ifnull",
        pipeline=[{"$project": {"s": {"$ifNull": ["$score", -1]}}}],
        note="$project $ifNull（COALESCE，score NULL 行取替换值）",
        expected_rows=(
            (90,),
            (-1,),
            (70,),
            (80,),
            (60,),
            (55,),
        ),
    ),
    PipelineCase(
        name="project_ltrim_rtrim",
        pipeline=[{"$project": {
            "l": {"$ltrim": {"input": {"$concat": [" ", "$name"]}}},
            "r": {"$rtrim": {"input": {"$concat": ["$name", " "]}}},
        }}],
        note="$project $ltrim/$rtrim（默认去空白，操作数为嵌套 $concat 表达式）",
        expected_rows=(
            ('Alice', 'Alice'),
            ("O'Brien", "O'Brien"),
            ('张伟', '张伟'),
            ('Bob', 'Bob'),
            ('Carol', 'Carol'),
            ('Dave', 'Dave'),
        ),
    ),
    PipelineCase(
        name="project_substr_cp_bytes",
        pipeline=[{"$project": {
            "cp": {"$substrCP": ["$name", 0, 2]},
            "bytes_neg": {"$substrBytes": ["$name", -2]},
        }}],
        note="$project $substrCP（0-based 定长）+ $substrBytes（负下标从末尾起）",
        expected_rows=(
            ('Al', 'ce'),
            ("O'", 'en'),
            ('张伟', '张伟'),
            ('Bo', 'ob'),
            ('Ca', 'ol'),
            ('Da', 've'),
        ),
    ),
    PipelineCase(
        name="project_strlen",
        pipeline=[{"$project": {"len_cp": {"$strLenCP": "$name"}, "len_bytes": {"$strLenBytes": "$name"}}}],
        note="$project $strLenCP/$strLenBytes（LENGTH，Unicode 名按码点计 2）",
        expected_rows=(
            (5, 5),
            (7, 7),
            (2, 2),
            (3, 3),
            (5, 5),
            (4, 4),
        ),
    ),
    PipelineCase(
        name="project_date_parts",
        pipeline=[{"$project": {
            "y": {"$year": "$order_date"},
            "m": {"$month": "$order_date"},
            "d": {"$dayOfMonth": "$order_date"},
            "h": {"$hour": "$order_date"},
            "mi": {"$minute": "$order_date"},
            "s": {"$second": "$order_date"},
        }}],
        collection="orders",
        note="$project 日期部分算子 $year/$month/$dayOfMonth/$hour/$minute/$second",
        expected_rows=(
            (2024, 1, 15, 10, 30, 45),
            (2024, 3, 22, 8, 0, 0),
            (2024, 7, 4, 23, 59, 59),
            (2024, 11, 30, 12, 15, 30),
            (2024, 5, 8, 9, 45, 10),
            (2024, 12, 25, 0, 0, 1),
        ),
    ),
    PipelineCase(
        name="project_date_tostring",
        pipeline=[{"$project": {"ymd": {"$dateToString": {"date": "$order_date", "format": "%Y-%m-%d"}}}}],
        collection="orders",
        note="$project $dateToString（STRFTIME/DATE_FORMAT/TO_CHAR 三方言差异）",
        expected_rows=(
            ('2024-01-15',),
            ('2024-03-22',),
            ('2024-07-04',),
            ('2024-11-30',),
            ('2024-05-08',),
            ('2024-12-25',),
        ),
    ),
    PipelineCase(
        name="project_array_slice",
        pipeline=[
            {"$match": {"tags": {"$ne": None}}},
            {"$project": {
                "first2": {"$slice": ["$tags", 2]},
                "mid": {"$slice": ["$tags", 1, 1]},
                "last1": {"$slice": ["$tags", -1]},
            }},
        ],
        note="$project $slice 三形式（前 n / pos+n / 末尾 n；空数组得 []）",
        expected_rows=(
            ('["a","b"]', '["b"]', '["b"]'),
            ('["ab","c"]', '["c"]', '["c"]'),
            ('[]', '[]', '[]'),
            ('["a","ab"]', '["ab"]', '["x"]'),
            ('["x"]', '[]', '["x"]'),
        ),
    ),
    PipelineCase(
        name="project_array_elem_isarray",
        pipeline=[
            {"$match": {"tags": {"$ne": None}}},
            {"$project": {"elem0": {"$arrayElemAt": ["$tags", 0]}, "is_arr": {"$isArray": "$tags"}}},
        ],
        note="$project $arrayElemAt（越界得 NULL）+ $isArray（JSON_VALID AND JSON_TYPE）",
        expected_rows=(
            ('a', 1),
            ('ab', 1),
            (None, 1),
            ('a', 1),
            ('x', 1),
        ),
    ),
    PipelineCase(
        name="project_concat_arrays",
        pipeline=[
            {"$match": {"_id": 5}},
            {"$project": {"all": {"$concatArrays": ["$tags", "$tags"]}}},
        ],
        note="$project $concatArrays（JSON_EACH UNION ALL 重组）",
        expected_rows=(
            ('["a","ab","x","a","ab","x"]',),
        ),
    ),
    PipelineCase(
        name="project_inline_agg",
        pipeline=[{"$project": {
            "sum_score": {"$sum": "$score"},
            "avg_age": {"$avg": "$age"},
            "min_score": {"$min": "$score"},
            "max_age": {"$max": "$age"},
        }}],
        note="$project 内联聚合 $sum/$avg/$min/$max（全局单行，无 GROUP BY）",
        expected_rows=(
            (355, 23.333333333333332, 55, 30),
        ),
    ),
    PipelineCase(
        name="group_composite_id",
        pipeline=[
            {"$group": {"_id": {"cat": "$category", "age": "$age"}, "n": {"$sum": 1}}},
            {"$sort": {"cat": 1, "age": 1}},
        ],
        note="$group 复合 _id（多 $ 字段 dict，输出多分组列而非 _id 列）",
        expected_rows=(
            ('alpha', 25, 1),
            ('alpha', 30, 1),
            ('beta', 18, 1),
            ('beta', 28, 1),
            ('gamma', 17, 1),
            ('gamma', 22, 1),
        ),
    ),
    PipelineCase(
        name="addfields_cond_ifnull",
        pipeline=[{"$addFields": {
            "vip": {"$cond": {"if": {"$gte": ["$score", 90]}, "then": True, "else": False}},
            "score2": {"$ifNull": ["$score", 0]},
        }}],
        note="$addFields $cond（布尔字面量 TRUE/FALSE）+ $ifNull",
        expected_rows=(
            (1, 90, 1, 'Alice', 25, 90, 'alpha', '["a","b"]', 1),
            (0, 0, 2, "O'Brien", 18, None, 'beta', '["ab","c"]', 2),
            (0, 70, 3, '张伟', 30, 70, 'alpha', '[]', 3),
            (0, 80, 4, 'Bob', 22, 80, 'gamma', None, 4),
            (0, 60, 5, 'Carol', 28, 60, 'beta', '["a","ab","x"]', 5),
            (0, 55, 6, 'Dave', 17, 55, 'gamma', '["x"]', 6),
        ),
    ),
]


def _self_check() -> int:
    """直接运行本脚本时的自检：64 case × 3 方言转换 + SQLite 参考执行比对。"""
    from mongo_2_sql import convert_mongo_pipeline_to_sql as conv

    db = create_test_db()
    convert_fail = 0
    rows_mismatch = 0
    for case in PIPELINES:
        for dialect in ("sqlite", "mysql", "postgresql"):
            try:
                conv(case.pipeline, case.collection, dialect=dialect)
            except Exception as e:  # noqa: BLE001 - 自检需收集全部失败
                convert_fail += 1
                print(f"[FAIL] {case.name} [{dialect}]: {type(e).__name__}: {e}")
        sql, _ = conv(case.pipeline, case.collection, dialect="sqlite")
        try:
            rows = [tuple(r) for r in db.execute(sql).fetchall()]
        except sqlite3.Error as e:
            rows_mismatch += 1
            print(f"[FAIL] {case.name} [exec]: {e}")
            continue
        expected = case.expected_rows
        if expected is None:
            continue
        if len(expected) == 1 and isinstance(expected[0], int):
            if len(rows) != expected[0]:
                rows_mismatch += 1
                print(f"[FAIL] {case.name}: expected {expected[0]} rows, got {len(rows)}")
        elif tuple(rows) != tuple(expected):
            rows_mismatch += 1
            print(f"[FAIL] {case.name}: rows mismatch")
    print(f"cases={len(PIPELINES)} convert_fail={convert_fail} rows_mismatch={rows_mismatch}")
    return 0 if convert_fail == 0 and rows_mismatch == 0 else 1


if __name__ == "__main__":
    import sys

    sys.exit(_self_check())
