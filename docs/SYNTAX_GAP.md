# MongoDB 聚合语法 → SQL 转换能力差距分析

> 对照 MongoDB 官方聚合管道语法，逐项标注本项目的支持度，并给出优先级与实现建议。
> 现状基于源码通读 + `tests/test_dialects.py`（三方言差异测试套件）实测。
> **更新于 2026-08-09（本轮 bug 修复 + 语法补齐后）**。
>
> ⚠️ **本文是 v0.1.6 时点快照**：正文中大量 ❌ 项已在后续版本实现
> （`$switch`、`$trim` 系、`$slice` 系、`$strLenCP/$strLenBytes`、`$exists`、
> `$stdDev*`、`$concatArrays`、`$isArray` 等）。当前权威支持矩阵见
> `README.md` 与 `tests/pipeline_suite.py`（64 case golden 套件）。

图例：✅ 支持　🟡 部分支持（有缺陷/限制）　❌ 不支持　🆕 本轮新增

## 零、方言覆盖（Dialect Coverage）🆕

本轮引入 `SQLDialect` 抽象层（`src/mongo_2_sql/dialects/`），将方言相关函数差异
（字符串拼接、TRIM、子串、日期、类型判断、标识符引用）收敛到 dialect 实例，
解析器统一调用 `context.dialect.<method>(...)`。

| 方言 | 关系型核心算子 | JSON / 数组算子 | 转换入口 |
|------|----------------|-----------------|----------|
| SQLite | ✅ 完整 | ✅ 完整（JSON1） | `dialect='sqlite'` |
| MySQL | ✅ 完整 | 🟡 `$all`/`$stdDev*`/`$push`/`$addToSet` 原生；其余回退 SQLite 语法 + 警告（v0.1.7） | `dialect='mysql'` |
| PostgreSQL | ✅ 完整 | 🟡 同 MySQL（jsonb 实现）（v0.1.7） | `dialect='postgresql'` |

**关系型核心算子**（三方言差异均已实现）：
- 字符串拼接：`||`（SQLite/PG） / `CONCAT()`（MySQL）
- TRIM：`TRIM(x, chars)`（SQLite） / `TRIM(BOTH chars FROM x)`（MySQL/PG）
- 子串：`SUBSTR` / `SUBSTRING` / `SUBSTRING(... FROM ... FOR ...)`（均做 0-based→1-based +1）
- 日期：`STRFTIME` / `DATE_FORMAT` + `EXTRACT` / `TO_CHAR` + `EXTRACT`
- 类型判断：`TYPEOF`+`JSON_TYPE` / `REGEXP`+`JSON_VALID` / `pg_typeof`+`jsonb_typeof`
- `$toString`：`CAST(... AS TEXT)` / `CAST(... AS CHAR)` / `CAST(... AS TEXT)`

**JSON / 数组算子**（SQLite 完整；MySQL/PG 部分原生，见上表）：
- `$unwind`、`$size`、`$slice`、管道式 `$lookup` 等在 MySQL/PG 下由
  `BaseExpressionParser.dialect_json` 捕获 `NotImplementedError`，
  回退 SQLite 风格语法并向 `context.warnings` 写入明确提示，不中断转换。

**下一步（P1）**：~~补齐 MySQL / PostgreSQL 的 JSON 算子~~ ——
✅（v0.1.7 已完成）：`$all`、`$stdDevPop/Samp`、`$push/$addToSet` 原生实现；
剩余 `$unwind/$size/$slice` 等仍回退 + 警告（`JSON_TABLE` / `jsonb_array_elements` 方向）。

## 一、聚合阶段（Stages）

| 阶段 | 状态 | 说明 / 限制 |
|------|------|------------|
| `$match` | ✅ | WHERE；比较/逻辑/存在/正则/类型均覆盖 |
| `$project` | ✅ | SELECT；含/排除、字段重命名、表达式投影 |
| `$group` | ✅ | GROUP BY + 聚合函数 |
| `$sort` | ✅ | ORDER BY |
| `$limit` | ✅ | LIMIT |
| `$skip` | ✅ | OFFSET |
| `$addFields` | ✅ | 已补全字符串/日期/条件/数组表达式（原 B5/B6 已修） |
| `$set` | ✅ 🆕 | `$addFields` 的官方别名，由 `SetStage` 承接 |
| `$count` | ✅ 🆕 | `CountStage`，生成 `COUNT(*) AS <name>` CTE，上游 WHERE 自动下沉 |
| `$sortByCount` | ✅ 🆕 | 展开为 `$group`+`$sort`，复用既有处理器 |
| `$unwind` | ✅ | `CROSS JOIN JSON_EACH`；`includeArrayIndex` 支持；`preserveNullAndEmptyArrays` 仍未实现 |
| `$lookup` | 🟡 | 等值连接 ✅；管道式子查询已生成 CTE 并按 `let`/`$expr` 重建 ON 条件，但仅识别 `$eq` 等值关联 |
| `$unset` | ❌ | `$project` 排除的别名，未映射 |
| `$out` / `$merge` | ❌ | 写回集合，超出查询转换范围 |
| `$facet` | ❌ | 多子管道，未实现 |
| `$bucket` / `$bucketAuto` | ❌ | 分桶，未实现 |
| `$redact` / `$replaceRoot` / `$replaceWith` | ❌ | 文档重塑，未实现 |
| `$sample` | ❌ | 随机抽样，未实现 |
| `$graphLookup` / `$search` / `$geo*` | ❌ | 图遍历 / 全文检索 / 地理，未实现 |

## 二、表达式操作符（Operators）

### 比较 Comparison
| 操作符 | 状态 | 说明 |
|--------|------|------|
| `$eq` `$ne` `$gt` `$gte` `$lt` `$lte` | ✅ | 比较 |
| `$in` `$nin` | ✅ | IN / NOT IN |
| `$cmp` | ❌ | 三路比较，未实现 |
| `$expr` | 🟡 | `$lookup` 管道内可用；通用 `$match` 场景未实现 |

### 逻辑 Logical
| 操作符 | 状态 | 说明 |
|--------|------|------|
| `$and` `$or` `$not` | ✅ | |
| `$nor` | 🟡 | 可用，但生成的条件串带多余尾随换行 |

### 元素 Element
| 操作符 | 状态 | 说明 |
|--------|------|------|
| `$exists` | ✅ | IS NULL / IS NOT NULL |
| `$type` | ✅ | BSON 类型别名 → `TYPEOF`；object/array 走 `JSON_TYPE` |
| `$regex` | ✅ | 转 LIKE，`%`/`_` 正确转义并带 `ESCAPE '\'` |
| `$mod`（查询上下文） | ❌ | 未实现（表达式上下文的 `$mod` 已支持） |

### 数组 Array
| 操作符 | 状态 | 说明 |
|--------|------|------|
| `$size` | ✅ | `JSON_ARRAY_LENGTH` |
| `$arrayElemAt` | ✅ | `JSON_EXTRACT` |
| `$slice` | ✅ 🆕 | `JSON_EACH` + `JSON_GROUP_ARRAY`，支持 `[arr,n]` / `[arr,-n]` / `[arr,pos,n]` |
| `$isArray` | ✅ 🆕 | `JSON_VALID` + `JSON_TYPE` |
| `$concatArrays` | ✅ 🆕 | `JSON_EACH` 展开 + `UNION ALL` + `JSON_GROUP_ARRAY` |
| `$all` | 🟡 | 用 LIKE 近似，语义不严谨 |
| `$elemMatch` | ❌ | 未实现 |
| `$filter` / `$map` / `$reduce` | ❌ | 未实现 |
| `$first` / `$last`（数组） | ❌ | 仅作累加器支持 |

### 聚合 Accumulators
| 操作符 | 状态 | 说明 |
|--------|------|------|
| `$sum` `$avg` `$min` `$max` `$count` | ✅ | |
| `$first` `$last` | ✅ | FIRST_VALUE / LAST_VALUE |
| `$push` `$addToSet` | ✅ | `JSON_GROUP_ARRAY`（addToSet 带 DISTINCT） |
| `$stdDevPop` `$stdDevSamp` | 🟡 | 映射 STDDEV_POP/SAMP（SQLite 无原生，需扩展） |

### 算术 Arithmetic
| 操作符 | 状态 |
|--------|------|
| `$add` `$subtract` `$multiply` `$divide` `$mod` | ✅ |

### 字符串 String
| 操作符 | 状态 | 说明 |
|--------|------|------|
| `$concat` | ✅ | 使用 SQLite 的 `\|\|`（`CONCAT()` 要 3.44+，兼容性差） |
| `$substr` `$substrBytes` `$substrCP` | ✅ | 自动完成 0-based → 1-based 下标转换 |
| `$toLower` `$toUpper` | ✅ | `LOWER` / `UPPER` |
| `$trim` `$ltrim` `$rtrim` | ✅ 🆕 | `TRIM` / `LTRIM` / `RTRIM`，支持 `chars` 参数 |
| `$strLenCP` `$strLenBytes` | ✅ 🆕 | `LENGTH` |
| `$toString` | ✅ 🆕 | `CAST(x AS TEXT)` |
| `$split` `$indexOfBytes` `$regexFind` `$replaceOne` | ❌ | 未实现 |

### 日期 Date
| 操作符 | 状态 |
|--------|------|
| `$year` `$month` `$dayOfMonth` `$hour` `$minute` `$second` `$dateToString` | ✅ |
| `$dateFromString` `$dateAdd` `$dateDiff` | ❌ |

### 条件 Conditional
| 操作符 | 状态 | 说明 |
|--------|------|------|
| `$cond` | ✅ | CASE WHEN（支持文档式与数组式两种写法） |
| `$ifNull` | ✅ | COALESCE |
| `$switch` | ✅ 🆕 | `CASE WHEN ... THEN ... ELSE ... END`，`branches` 缺失时报错 |

### 字面量 Literal
| 操作符 | 状态 |
|--------|------|
| `$literal` | ✅ |

## 三、剩余差距与优先级建议

### P1（下一轮建议完成）
1. **标识符引用** —— 输出别名与关键字冲突时（`AS all`、`AS order`）生成非法 SQL，应统一加双引号。
2. **`$unset` 阶段** —— 映射到 `$project` 排除模式，成本极低。
3. **`$elemMatch`** —— 基于 `JSON_EACH` 的 `EXISTS` 子查询实现。
4. **通用 `$expr`（`$match` 上下文）** —— 允许 `$match` 中做字段间比较。
5. **`$unwind` 的 `preserveNullAndEmptyArrays`** —— 改为 `LEFT JOIN JSON_EACH(...) ON 1=1`。

### P2（高复杂度 / 超出查询转换范畴）
6. `$facet` / `$bucket` / `$bucketAuto`
7. `$replaceRoot` / `$replaceWith` / `$redact`
8. `$filter` / `$map` / `$reduce`（需递归 CTE 或用户自定义函数）
9. `$graphLookup`（需递归 CTE）
10. 多方言渲染器（PostgreSQL / MySQL），`$stdDev*`、`$first`/`$last` 在不同方言下的窗口函数实现

## 四、扩展实现规范（遵循项目风格）

- 新**阶段**：在 `src/mongo_2_sql/stages/<name>/` 下新增 `stage.py`（继承 `CTEStageProcessor` 或 `StageProcessor`）+ `__init__.py`，必要时加 `expr.py`，并在 `core/stage_loader.py` 的 `BUILTIN_STAGES` 注册。
  - 需要产生中间结果集的阶段（新增列、聚合）继承 `CTEStageProcessor`，通过 `process_with_cte` + `build_cte_sql` 实现。
  - 只影响 SELECT 尾部子句的阶段（`$limit`/`$skip`/`$sort`）直接继承 `StageProcessor`。
  - 语法糖阶段（如 `$sortByCount`）优先展开复用既有处理器，不要重复实现逻辑。
  - **注意**：`process_with_cte` 会清空 `where_conditions`，上游 `$match` 的条件必须在 `build_cte_sql` 中主动下沉到 CTE 内。
- 新**操作符**：先加入 `core/expr_parser_base.py` 对应的 `XXX_OPERATORS` 集合（这样 `is_known_operator` 才能正确识别），再在 `stages/project/expr.py` 的对应 `_parse_xxx_operator` 中扩展分支。`$addFields` 会自动复用 project 的实现。
- 复杂操作符单独抽 `_parse_<name>_operator` 类方法，保持 `_parse_expression_value` 的分发逻辑清爽。
- 每个新增能力**必须**在 `tests/test_dialects.py` 中补齐对应方言差异断言（含 MySQL / PostgreSQL 回退 + 警告），SQLite 参考引擎执行验证放入第 5 层。
