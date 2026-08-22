# mongo-2-sql 代码问题分析与解决方案报告

> **审计方式**：本报告完全基于代码本身与实测结果（读源码 + 构造最小管道实际运行 + sqlite3 内存库执行验证），
> 未采用项目内任何既有文档（docs/、README、变更记录等）的结论。
> **审计基线**：Python 3.13.5（项目 .venv）；ruff：src/ 0 告警（build_script.py 4 项）；pytest：33/33 通过。
> **审计执行**：三名独立分析员分工（核心层/方言/渲染 · 阶段处理器 · 测试/示例/构建/CLI）+ captain 独立复核，
> 交叉去重后统一编号。每条问题均含位置、证据（最小输入 + 实际输出）、影响与解决方案。
> **严重度定义**：P0 = 安全 / 数据级错误 / 发布阻断；P1 = 明显缺陷（非法 SQL、语义错误、功能失效）；P2 = 次要 / 死代码 / 风格。

---

## 一、项目代码结构总览（纯代码视角）

```
src/mongo_2_sql/
├── __init__.py            # 包导出：convert 入口、MongoToSQLConverter、PipelineRuntime 等
├── converter.py           # 主入口 convert_mongo_pipeline_to_sql + 便捷函数 + 转换器类
├── main.py                # CLI（argparse：-f/-p/stdin 三种输入、-d 方言、-o 输出）
├── core/                  # 运行时核心
│   ├── pipeline_runtime.py   # 按序执行阶段，收集 errors/warnings
│   ├── stage_base.py         # RenderContext（查询状态容器）+ StageProcessor 抽象基类
│   ├── stage_loader.py       # 内置 12 阶段的静态映射 + 自定义注册
│   ├── cte_manager.py        # CTE 命名/注册/输出 WITH 子句
│   ├── cte_stage_base.py     # CTE 阶段基类（process_with_cte + 状态清理）
│   ├── query_block.py        # SELECT..OFFSET 统一拼装器
│   └── expr_parser_base.py   # 操作符集合 + _value_to_sql 字面量转换
├── stages/                # 12 个阶段：match/project/group/add_fields(+$set)/lookup/
│   │                      #   unwind/sort/sort_by_count/limit(+$skip)/count
│   └── <name>/{stage.py, expr.py}
├── dialects/              # SQLDialect 抽象 + sqlite/mysql/postgres 三方言实现
└── renderer/              # SQLRenderer：context.to_sql() + sqlparse 美化
tests/test_dialects.py     # 唯一测试文件（33 用例，三方言差异组织）
demo_complex_pipeline.py   # 演示脚本（含参考执行结果）
pipeline.json              # 仓库自带示例管道
build_script.py            # uv build + twine upload 发布脚本
```

**架构评价**：分层清晰（运行时 / 阶段插件 / 方言抽象 / 渲染），QueryBlock 统一拼装消除了"漏拼子句"一类结构性 bug，
方言抽象接口设计合理，StageLoader 静态映射可维护。主路径（简单 match/project/group/sort/limit、等值 lookup、
JSON 算子在 SQLite 下）实测可用，33 个测试全绿。

**但整体风险显著高于测试呈现**：三类系统性弱点贯穿全库——
1. **零转义**：标识符与字面量几乎从不转义/引用，注入面 10+ 处；
2. **"解析不了就静默丢弃"**：未实现的算子/条件一律返回空串，把错误转化为"全表匹配"或"列消失"，比报错危险得多；
3. **重构半成品残留**：git 工作区有一轮未提交的大重构（37 文件、-3517/+950 行），留下大量死代码、名不副实的接口、
   与实现脱节的注释，且本轮发现的多数 P0 正落在重构触碰过的 CTE/状态管理边界上。

---

## 二、问题清单

### 2.1 P0（10 条：安全 / 数据级错误 / 发布阻断）

#### P0-01｜SQL 注入面广泛：标识符与字面量零转义（10+ 处入口）
- **位置（结构性根因）**：`core/stage_base.py:177-191`（`RenderContext.quote_identifier` 是"引用后等于原样返回"的空实现，零调用点）；
  `dialects/{base,sqlite,mysql,postgres}.py` 的 `quote_ident`（4 个实现全部是死代码）；`stages/match/expr.py:446-464`（`_quote_field` 名为引用实为拼前缀）。
- **注入入口（全部实测可触发）**：
  | # | 入口 | 位置 | 实测证据 |
  |---|------|------|----------|
  | 1 | CLI `-c` 集合名 | main.py:230 → query_block.py:90 | `-c 'users; DROP TABLE users--'` → `FROM users;\nDROP TABLE users-- AS t` |
  | 2 | $match 字段名 | match/expr.py:458 | `{"name; DROP TABLE docs--":1}` → 断句 |
  | 3 | $regex pattern | match/expr.py:395-397 | 载荷 `"a' OR 1=1 -- \n) -- "` 生成**合法 SQL 且过滤被完全绕过**（实测返回全部行） |
  | 4 | $text $search | match/expr.py:362 | 载荷 `"x' OR 1=1 OR name='"` → 全行返回（注入生效） |
  | 5 | $size 值 | match/expr.py:328 | `{"$size":"1; DROP TABLE docs--"}` → 直接拼入 |
  | 6 | 字面量 dict/list | expr_parser_base.py:152-161 | `json.dumps` 后包单引号但不转义：`{"k":"it's"}` → 语法错误/注入；**MySQL 下反斜杠也不转义**（值改变/断句） |
  | 7 | $group 常量 _id | group/expr.py:52 | `{"_id":"O'Brien"}` → `SELECT 'O'Brien' AS _id` 语法错误 |
  | 8 | group/project/count/sort 输出别名与字段名 | group/expr.py:153 等 | `{"n; DROP TABLE docs--":{"$sum":1}}` → 注入（各模块同款） |
  | 9 | $lookup from/as/localField | lookup/stage.py:90-93 | `from: "orders; DROP TABLE docs--"` → 断句 |
- **影响**：任何用户输入（管道、集合名）均可控制生成的 SQL；即使不考虑恶意输入，含单引号的数据/字段名也会产生非法 SQL。
- **方案**：
  1. 新增 `SQLDialect.quote_string(s)`（sqlite/pg：单引号翻倍；mysql：先反斜杠翻倍再单引号翻倍）与真正可用的 `quote_ident`（转义内嵌引号），
  2. 在 core 提供统一的 `literal(value)` / `ident(name)` 助手，match/group/project/add_fields/count/sort/lookup **所有拼接点改走助手**（消灭 9 个入口），
  3. `_value_to_sql` 增加 dialect 参数（改签名），dict/list 的 JSON 序列化结果同样过 `quote_string`，
  4. validate 层对 `$size` 要求 int、`$regex/$text` 要求 str。

#### P0-02｜null 比较语义恒假（最高频查询形态直接出错）
- **位置**：match/expr.py:156-158、249-250（底层 `_value_to_sql(None)='NULL'`）。
- **证据**：表含 (age=NULL)×2 + (age=5)。`{"$match":{"age":null}}` → `t.age = NULL` 实测 0 行（应 2 行）；
  `{"age":{"$ne":null}}` → `!= NULL` 实测 0 行（应 1 行）。SQL 三值逻辑下 =/!= NULL 恒为 unknown。
- **方案**：比较分支对 `None` 值改生成 `IS NULL` / `IS NOT NULL`（`_parse_field_condition` 与 `_parse_comparison_operator` 各一处）。

#### P0-03｜管道式 $lookup 关联条件识别失败时静默退化为 ON 1=1（笛卡尔积 + 吞错）
- **位置**：lookup/stage.py:148-158（fallback `'1=1'`）、113-116（let 只认简单 `"$field"`）。
- **证据**：(a) 子管道无 $expr → `LEFT JOIN cte_1 AS orders ON 1=1`，5 文档×2 订单=10 行（Mongo 应 5 行）；
  (b) let 用表达式 `{"c":{"$toInt":"$_id"}}` → ON 1=1；
  (c) 子管道非法（`[{"$bogusStage":1}]`）→ 子运行时错误被完全吞掉，外层不报任何错，输出 15 行笛卡尔积。
- **方案**：① 无法构造 ON 条件时抛错（"需可识别的 $expr $eq 关联"）；② 检查 `sub_runtime.has_errors()` 并向上抛；③ let 非简单 $ 引用时显式报错。

#### P0-04｜$lookup 行扇出放大下游聚合 + 下游无法引用 as.field
- **位置**：lookup/stage.py:90-93（裸 LEFT JOIN）+ group/stage.py:84-92（JOIN 随 group CTE 固化）。
- **证据**：demo 管道实测 **A|n=8 / B|n=2**，MongoDB 语义应为 A|1 / B|1（最小例：match+lookup+group，Alice n=2 应为 1）；
  `{"$sort":{"orders.amount":-1}}` → `ORDER BY t.orders.amount` 实测 no such column（连接列被拍平，as.field 引用断裂）。
- **方案**：短期——简单式文档注明"仅建议 1:1，下游只能引用拍平列"，标识符过 quote_ident；
  长期——简单式改为子查询按 key 聚合（JSON 数组聚合）生成真正的数组字段，对齐 Mongo 语义后再参与外层聚合。

#### P0-05｜$unwind 展开字段对下游完全不可见（元素值列被后续 CTE 阶段丢弃）
- **位置**：unwind/stage.py:50-54（不建 CTE，`SELECT *, value AS tags` 同名双列）+ 各 CTE 阶段重建 SELECT 时整体丢弃。
- **证据**：(a) `[unwind tags, match tags='a']` → WHERE 引用原 JSON 数组列，实测 0 行（应 2 文档）；
  (b) `[unwind{includeArrayIndex:idx}, sort idx:-1]` → no such column；
  (c) `[unwind, project {tags:1}]` → tags 仍是数组字符串 `'["p","q"]'`（应为 'p'/'q'）。
- **方案**：unwind 改走 `process_with_cte`，把展开列（基表列 + `value AS field`）显式枚举进 CTE，后续阶段自然引用 CTE 列。

#### P0-06｜$unwind 作末阶段：SELECT * 泄漏 9 个 json_each 虚拟表列 + tags 重复
- **位置**：unwind/stage.py:51 + query_block.py:84-85（select 为空 → `*`）。
- **证据**：实测结果 17 列，含 key/value/type/atom/id/parent/fullkey/path 等 json_each 内部列，且两个 tags 列。
- **方案**：与 P0-05 同解——CTE 内显式枚举列，不用 `*`。

#### P0-07｜$match 嵌套子文档条件被静默丢弃（匹配全部）
- **位置**：match/expr.py:161-186、188-222（value 为 dict 且键不以 $ 开头时，逐键当"未知操作符"返回空串）。
- **证据**：`{"meta":{"b":1}}`（子文档条件）→ 整个条件消失，无 WHERE，实测 3 行全返。
- **方案**：识别"子文档路径"：value 为 dict 且键不以 $ 开头 → 走 `JSON_EXTRACT` 支持，或显式抛"不支持"，**禁止静默丢弃**。

#### P0-08｜$match 未实现算子静默丢弃 → 全表匹配（含语义反转）
- **位置**：match/expr.py:128-132（$not 操作数）、341-364（$where/$expr/$text 顶层）、311-339（$elemMatch）。
- **证据（全部实测返回全部行）**：`{"age":{"$not":{"$gt":18}}}`（$not 的正则/表达式主用法，SQLite 下 `NOT 'abc'` 恒真，**语义完全反转**）；
  顶层 `{"$expr":{"$gt":["$age",18]}}`（$expr 是常用语法）；`{"$where":...}`；`{"tags":{"$elemMatch":...}}`（$elemMatch 在集合中却无实现分支）。
- **方案**：`_parse_single_operator`/`_parse_logical_operator` 对不识别的操作符 **raise "unsupported operator"**（至少 warning + `1=0` 不可能条件），
  $not 支持正则取反与 $expr，$elemMatch 基于 JSON_EACH 实现或明确报错。

#### P0-09｜pipeline.json 示例生成不可执行 SQL，CLI 却报成功
- **位置**：pipeline.json:10（$group 之后 $project 引用 name/category/amount/al——分组后输出只剩 _id/totalAmount/count）。
- **证据**：`mongo2sql -f pipeline.json -c users` 实测退出码 0，SQL 三方言均不可执行（sqlite：no such column: t.name）。
- **方案**：示例改为 `{"_id":1,"totalAmount":1,"count":1}`；转换器对"投影引用上游不存在的列"应报明确错误而非静默产出。

#### P0-10｜demo_complex_pipeline.py 执行结果语义错误 + Windows GBK 崩溃
- **位置**：demo_complex_pipeline.py:29-47、92、100-109。
- **证据**：自带"参考执行结果"实测输出 A|n=8 / B|n=2（MongoDB 应为 1/1，根因 = P0-04 + P0-05 叠加）；
  本机默认 GBK 控制台运行，`print("⚠ warnings:")` 抛 UnicodeEncodeError，脚本崩溃、"执行结果"永远看不到。
- **方案**：先修 P0-04/P0-05；demo 中断言 n 值作为语义基准；警告标记改 ASCII（或 `sys.stdout.reconfigure(errors='replace')`）。

### 2.2 P1（24 条：非法 SQL / 语义错误 / 功能失效）

#### CTE 边界与位置语义
- **P1-01｜CTE 阶段不固化上游 limit/offset/order_by → 位置语义错乱**
  位置：cte_stage_base.py:60-71（`_clear_context_state` 不清 order_by/limit/offset）。
  证据：`[{"$limit":2},{"$group":...}]` → LIMIT 作用在分组**之后**，实测返回 (X,2),(Y,2)（应仅 (X,2)）；
  `[{"$limit":2},{"$count":"n"}]` → n=5（应 2）。
  方案：build_cte_sql 将 limit/offset 写入内层 QueryBlock（先限后聚）；order_by 下沉进 CTE 或丢弃并 warning。
- **P1-02｜多个 $limit/$skip 后值覆盖**：`[limit 1, limit 10]` → LIMIT 10（应 1）；`[skip 5, skip 10]` → OFFSET 10（应 15）。
  方案：limit 取 min、skip 累加。
- **P1-03｜has_aggregation 设计缺陷 → 元数据恒 False、project post-agg 分支全死**
  位置：group/stage.py:76 置 True 后同栈被 cte_stage_base.py:71 清回 False。
  证据：metadata['has_aggregation'] 恒 False（实测）；project/expr.py:297-304 的 post-agg 分支恒不可达。
  方案：重设该标志语义（CTE 化后"聚合后"由 from_table 是否 cte 判定），或删除死分支并修正元数据。

#### 生成非法 SQL（默认方言/全部方言）
- **P1-04｜保留字字段/表名不加引号**：`{"$match":{"order":1}}` → `t.order`，sqlite 执行 syntax error。
  方案：随 P0-01 接线 quote_ident。
- **P1-05｜$first/$last → 无 OVER 的窗口函数，三方言全非法**：sqlite 实测 "misuse of window function FIRST_VALUE()"。
  方案：明确抛"不支持"（GROUP BY 无组内序，无法忠实实现），或上游有 ORDER BY 时用窗口函数+去重子查询改写并注明近似。
- **P1-06｜$stdDevPop/$stdDevSamp → SQLite 无此函数**：实测 "no such function: STDDEV_POP"，**无警告**。
  方案：纳入 dialect 接口；SQLite 用 sqrt(方差) 公式实现或 NotImplementedError 回退+警告。
- **P1-07｜$push/$addToSet 硬编码 JSON_GROUP_ARRAY（SQLite 专属）**：mysql 方言实测仍输出 JSON_GROUP_ARRAY 且 warnings 为空。
  方案：经 `dialect_json` 路由（MySQL→JSON_ARRAYAGG、PG→jsonb_agg），未实现则 warning。
- **P1-08｜$project 内联聚合兜底 op.upper() 生成不存在的函数**：$push→`PUSH()`、$first→`FIRST()`；`$sum:1` → `SUM(*)`（sqlite 实测 wrong number of arguments）。
  方案：与 group 累加器实现对齐；`$sum:1` → `COUNT(*)`。
- **P1-09｜$skip 单独使用 → 无 LIMIT 的 OFFSET**：sqlite 实测 "near OFFSET: syntax error"；MySQL 同样要求 LIMIT 在前。
  方案：新增 `SQLDialect.limit_offset(limit, offset)`：sqlite 补 `LIMIT -1`、mysql 补大数 LIMIT、pg 原样。
- **P1-10｜$in []/$nin [] → IN ()**（MySQL/PG 语法错误）；**$or []/$nor [] 语义相反**（均匹配全部，Mongo 应 $or [] 匹配空集、$nor [] 匹配全部）。
  方案：`$in []→1=0`、`$nin []→1=1`、`$or []→1=0`、`$nor []→1=1`、`$and []→1=1`。
- **P1-11｜嵌套字段路径 a.b → 假列 t.a.b**：match `{"meta.k":"v"}`、unwind `$meta.k`、sort、sortByCount 同病，实测 no such column。
  方案：validate 拒绝含 '.' 路径（或统一走 JSON_EXTRACT 支持），二选一，不生成假列。
- **P1-12｜$sortByCount 表达式形式完全失效**：`{"$toLower":"$city"}` → 操作符名被当键名，实测输出 `t.city AS $toLower`（LOWER 未生效、列名错误）。
  方案：dict 形式走 group 的"表达式 _id"路径（`_parse_expression` 后 AS _id），而非复合键路径。

#### $match 算子族缺陷
- **P1-13｜$all：子串匹配语义错误 + || 方言泄漏**：`field LIKE '%' || item || '%'` 是子串而非元素匹配（`{"$all":[","]}` 实测命中恰好含逗号的文档）；
  MySQL 默认 `||` 是逻辑 OR → 恒真（实测 mysql 输出仍为 ||，无 warning）。
  方案：元素匹配用 `EXISTS (SELECT 1 FROM JSON_EACH(field) je WHERE je.value = item)`，拼接走 dialect。
- **P1-14｜$regex→LIKE 覆盖漏洞**：只转换 `. .*. ? ^ $`；`a+b`→匹配字面 a+b、`^[a-d]`→`'[a-d]%'`、`Bob|Carol` 实测 0 行（应命中两行）；
  $options 只认 'i'（m/s 静默忽略）；`ESCAPE '\\'` 在 MySQL 下被反斜杠吞引号而非法。
  方案：三方言生成原生正则（sqlite REGEXP 需 UDF 时退而求其次），无法安全转换的 pattern 显式报错；ESCAPE 字面量按 dialect 生成。
- **P1-15｜$type 数组参数被 str()**：`{"$type":["int","null"]}` → `TYPEOF(t.age) = '['int', 'null']'`。
  方案：list 逐项 type_check 后 OR 连接。

#### 其他阶段缺陷
- **P1-16｜$unwind 其余路径**：preserveNullAndEmptyArrays 被解析但丢弃（实测 5 行应 7 行）；嵌套 path 生成非法别名/列；
  双 unwind 不同字段 → 笛卡尔 fan-out，同字段 → 靠 dict.fromkeys 去重"碰巧不炸"；标量列 → 运行期 malformed JSON。
  方案：随 P0-05 CTE 化解决多 unwind 与下游可见性；preserve 用 LEFT JOIN+COALESCE 或明确不支持；标量列 JSON_VALID 保护。
- **P1-17｜$addFields 同名新字段生成双列而非覆盖**：`{"name":{"$toUpper":"$city"}}` → CTE 两个 name 列，后续 $sort 按原列排（实测）；`{"_id":99}` 双 _id 列。
  方案：CTE 显式枚举列（旧列被新列替换）；validate 至少拒绝 _id。
- **P1-18｜算术算子不递归嵌套表达式**：`{"$add":[{"$multiply":["$age",2]},1]}` → 嵌套 dict 被转成 JSON 字面量，实测结果恒为 1（正确值 61/35/81/51/67）。
  方案：算术操作数改走 `_parse_operand`（已支持嵌套 dict）。
- **P1-19｜$divide 在 SQLite 为整数除法**：17/2 → 8（应 8.5）。方案：$divide 单独交 dialect（sqlite 用 CAST AS REAL 或 *1.0）。
- **P1-20｜$project 排除模式完全失效**：`{"city":0}`/`{"_id":0}` → 仍 SELECT *（静默 no-op）；混用 `{"city":0,"name":1}` → `0 AS city` 垃圾列；
  排除+表达式 → 丢失其余全部字段。方案：无列元数据无法泛化——validate 拒绝排除模式（或要求显式列举），至少不能静默 no-op。
- **P1-21｜管道式 $lookup 其余路径**：子管道 `PipelineRuntime(from_table)` 未传 dialect（外层 mysql、内层出 `||`，无 warning，且嵌套 WITH cte_1 名遮蔽）；
  ON 引用子管道输出不存在的字段（子管道以 $group 结尾，实测 no such column）。
  方案：透传 `context.dialect.name`；子 CTE 续外层编号；执行后校验 ON 字段存在。
- **P1-22｜静默丢弃族（非 match）**：group 未知累加器 `{"t":{"$foo":1}}` validate 放行后静默丢列；
  addFields 嵌套对象字面量 `{"meta":{"x":1}}` 静默丢列（应走 JSON 字面量）；CLI 未知阶段仅记 warning、退出码 0 且**不打印任何提示**（`-p '[{"$badStage":1}]'` 实测"成功"）。
  方案：validate 与 process 能力对齐；dict 值先判"是否操作符表达式"（单键且键以 $ 开头）否则按字面量；CLI 有 warnings 时打印 stderr 并支持 --strict 非零退出。
- **P1-23｜build_script.py 发布路径不可用**：Windows GBK 控制台第一处中文 emoji print 即 UnicodeEncodeError 崩溃（B-01）；
  `twine upload 'dist/*'` 无 shell 不展开，必然 No files found（B-02）；检查目标（setup.py/MANIFEST.in/.c）全部不存在，校验形同虚设（B-03）；
  构建后 rmtree 误删开发环境 src/egg-info（B-04，实测发生）；相对路径未锚定项目根（B-07）。
  方案：输出改 ASCII 或 reconfigure utf-8；glob.glob 枚举真实文件；删除假校验改为"wheel 含全部模块"真校验；只清 build/dist。
- **P1-24｜$slice 负 n 元素顺序颠倒**（实测 ["p","q"] → ["q","p"]）；`$substr` 负起始仅 SQLite 碰巧正确、MySQL/PG 错误。
  方案：负 n 先切片再反转，或 ORDER BY 后二次反转；substr 负 start 按 LEN(expr)+start+1 计算或明确不支持。

### 2.3 P2（次要 / 死代码 / 工程性，共 19 组）

| 编号 | 位置 | 问题 | 方案 |
|------|------|------|------|
| P2-01 | project/stage.py:117-145、46-83；4 个 CTE 阶段 | **死代码全家**：`_process_traditional` 零调用；`should_use_cte/_should_use_cte` 抽象接口从未被 `process_with_cte` 查询（4 个实现全是摆设）；类 docstring 示例与 CTE 实际输出失真 | 删除死分支；`should_use_cte` 要么接入流程要么删除 |
| P2-02 | core 多处 | **死字段/死参数**：group `having_conditions` 恒空；`unwind_info`、`select_distinct` 无读写方；`CTEInfo.dependencies` 无消费方（WITH 按插入序输出）；`stage_loader.stages_package` 参数声明即弃用；sort 的 bool 分支被 int 分支先吃掉永不可达 | 逐一删除或接线 |
| P2-03 | core/pipeline_runtime.py:48-59 | **公开 API 状态残留**：PipelineRuntime（在 __all__ 导出）复用 execute() 不重置 context，实测第二次执行残留第一次的 WHERE 与 CTE | execute() 起始重建 context（抽 _reset_context） |
| P2-04 | core/query_block.py 多处 | `dict.fromkeys` 对列/条件/子句/JOIN 一律去重，把列表当集合——重复 JOIN 被静默吞掉（双 unwind 同字段靠它"碰巧不炸"） | 去掉盲去重，重复即错误 |
| P2-05 | core/pipeline_runtime.py:104-105；main.py:248 | 库代码 `traceback.print_exc()` 打 stderr，且 continue 在已破坏的 context 上继续跑后续阶段（连锁垃圾） | 库改 logging 并快速失败；堆栈仅 CLI 保留 |
| P2-06 | renderer/sql_renderer.py | sqlparse `reindent` 是尽力而为格式化，无"不破坏 SQL"契约（代码注释显示已踩过别名被大写关键字化的坑） | 补"格式化后可被 sqlite 解析"的回归自检；docstring 名不副实（实际全方言使用） |
| P2-07 | converter.py:78 | `stages_processed=len(pipeline)` 计入被跳过的阶段，元数据失真 | 区分 total/processed/skipped |
| P2-08 | converter.py:165-183、209-269 | `convert_single_stage` 不检查 has_errors（非法 $limit 实测静默返回 `SELECT * FROM t`）；三个便捷函数（mongo_match/project/group_to_sql）未设置 dialect，恒出 SQLite 口味 | 与主入口一致抛错；便捷函数加 dialect 参数 |
| P2-09 | converter.py:125-163 | **stage_loader 参数被 convert() 静默忽略**：注入自定义 StageLoader 后经 convert() 仍报"not supported"（实测） | convert_mongo_pipeline_to_sql 增加 stage_loader 透传，或从构造函数移除 |
| P2-10 | dialects/mysql.py:64-91 | $type 用 REGEXP 值形态近似类型（"123" 字符串被误判 number），无警告 | 增加警告明示近似；有 schema 时用 information_schema |
| P2-11 | dialects + stages JSON 路径 | MySQL/PG 的 JSON 算子回退 SQLite 语法**仅 warning**——"convert to mysql" 仍交付 mysql 上跑不了的 SQL | 实现对应方言函数（JSON_TABLE/jsonb_*），或转换期硬失败 |
| P2-12 | pyproject.toml | typing-extensions 依赖条件（<3.10）与 requires-python(>=3.10) 矛盾，死依赖已打入 wheel；ruff `ignore BLE001` 纵容盲 except | 删除死依赖；去掉 BLE001 ignore，必要处 # noqa 精准豁免 |
| P2-13 | pyproject vs 安装态 | **版本漂移**：pyproject 0.1.6，安装元数据 0.1.5，`__version__` 实测 '0.1.5'；__init__ 兜底又硬编码 '0.1.6' 双处维护 | 改版本后重跑 `pip install -e .`；版本只从 importlib.metadata 读 |
| P2-14 | src/__init__.py | src 布局下多余的包初始化文件 | 删除 |
| P2-15 | main.py:58、191-200、62-92 | CLI：choices 与方言注册表不一致（漏 mariadb/postgres/pg 别名）；--list-stages 四个阶段描述为空；help 未说明 -f/-p/stdin 优先级与 --no-validate 真实语义；-o 无结尾换行、状态信息走 stdout | 逐一对齐 |
| P2-16 | core/expr_parser_base.py:131-163 | `_value_to_sql` 对 inf/nan 输出裸字面量（多方言非法）；未知类型 `str(value)` 直接拼入；json 在函数内 import | 不支持类型抛 ValueError；json 移顶层 |
| P2-17 | dialects/*.py _translate_date_format | $dateToString 未知 token（%e/%T）不校验直通目标函数 | 未知 token 报错或明确警告 |
| P2-18 | __init__.py vs dialects/__init__.py | get_dialect 与三方言类未顶层导出，不在 __all__ | 顶层 re-export |
| P2-19 | build_script.py | ruff 4 项（I001、PLW1510×2、F541）；uv 缺失时诊断张冠李戴；twine 未安装无指引 | ruff --fix；诊断对齐 |

---

## 三、解决方案路线图

### 批次 1：安全与数据正确性（P0，发布阻断，建议 1 个迭代内完成）
| 步骤 | 内容 | 涉及文件 | 验证方式 |
|------|------|----------|----------|
| 1.1 | 统一转义基础设施：`SQLDialect.quote_string` + 真 `quote_ident`（转义内嵌引号）+ core 的 `literal()/ident()` 助手 | dialects/*.py、core/expr_parser_base.py | 新单测：单引号/反斜杠/保留字/分号载荷，三方言 |
| 1.2 | 全部拼接点接入助手（9 个注入入口 + 保留字） | match/group/project/add_fields/count/sort/lookup 的 stage+expr | P0-01 全部载荷回归；`{"order":1}` 可执行 |
| 1.3 | null 语义：`IS NULL / IS NOT NULL` | match/expr.py | 含 NULL 数据的 sqlite 执行断言 |
| 1.4 | "静默丢弃 → 显式失败"政策：match 未识别算子/子文档、$not 操作数、$elemMatch、$or []/$nor []、group 未知累加器、addFields 对象字面量 | match/expr.py、group、add_fields | pytest.raises / warnings 断言；原"匹配全部"用例全部翻转 |
| 1.5 | lookup 加固：ON 1=1 → 抛错；子运行时错误上抛；方言透传；简单式语义文档化 | lookup/stage.py | L-1 三类场景回归 |
| 1.6 | unwind CTE 化 + 显式列（解决下游可见性、json_each 列泄漏、多 unwind） | unwind/stage.py | unwind+match/sort/project 组合执行断言 |
| 1.7 | 修正门面示例：pipeline.json 投影字段；demo 断言 n 值；GBK 输出改 ASCII | pipeline.json、demo_complex_pipeline.py | CLI 跑 pipeline.json 退出 0 且 SQL 可执行；GBK 环境跑 demo 不崩 |

### 批次 2：非法 SQL 与位置语义（P1）
| 步骤 | 内容 | 涉及文件 |
|------|------|----------|
| 2.1 | CTE 边界消费 limit/offset/order_by；多 $limit/$skip 取 min/累加 | cte_stage_base.py、group/project/addFields/count 的 build_cte_sql、limit/stage.py |
| 2.2 | 累加器族：$first/$last/$stdDev*/$push/$addToSet/$sum:1 按 dialect 路由，不支持则报错+警告（sqlite STDDEV 用方差公式） | group/expr.py、project/expr.py、dialects/*.py |
| 2.3 | $skip 单独 → dialect.limit_offset 补 LIMIT | query_block.py、dialects/*.py |
| 2.4 | $in []/$nin []、嵌套路径 a.b 拒绝、$all 元素匹配、$regex 原生化/报错、$type 数组、$sortByCount 表达式路径 | match/expr.py、unwind/sort/sort_by_count |
| 2.5 | $project 排除模式拒绝或显式列举；算术嵌套递归；$divide 方言化；$addFields 同名覆盖；$slice/$substr 边界 | project/expr.py、add_fields |
| 2.6 | build_script.py：ASCII 输出、glob 真实文件、删假校验、不误删 egg-info、路径锚定 | build_script.py |

### 批次 3：死代码清理与工程卫生（P2）
- 删除 P2-01/P2-02 全部死代码（约 150+ 行），修正失真的 docstring；
- PipelineRuntime.execute 重置 context；去 dict.fromkeys 盲去重；logging 替代 print_exc；
- pyproject 清理（死依赖、BLE001、版本单源）；CLI 对齐（choices/描述/help/-o）；
- ruff 清零（含 build_script.py）。

### 批次 4：测试补齐（与批次 1/2 同步进行，每修一个问题补对应回归）
- **错误路径**：pytest.raises 覆盖非法阶段值、未识别算子、注入载荷（SQL 必须不可执行或报错，而非"成功"）；
- **执行层全量断言**：所有 sqlite 真实执行用例改为"期望结果集 == 实际行值"（当前多数只断言行数/非空）；
- **补盲区算子**：$exists/$in/$nin/$all/$elemMatch/$size/$regex($options)/$not/$or[]/$eq:null；group 全部 12 个累加器；project 排除模式/重命名/$divide/嵌套算术；unwind+CTE 组合/对象形式；
- **CLI 测试**：subprocess 调 mongo2sql（三种输入、错误码、--metadata、warnings 输出）；
- **冒烟门禁**：CI 中跑 demo_complex_pipeline.py 与 pipeline.json，断言 demo 的 n 值与 SQL 可执行性。

### 批次 5：发布前
- 重新 `pip install -e .` 消除版本漂移；CI 断言 importlib.metadata 版本 == pyproject；
- 补 [project.optional-dependencies] dev（pytest/ruff）；
- 工作区大重构（37 文件未提交）按主题拆提交，避免后续回滚困难。

---

## 四、测试盲区补充建议（对应现有 33 用例）

现有套件"三方言差异"组织清晰，但断言集中在少数算子的正确路径，**本次全部 P0 均位于测试盲区**：
1. **静默丢弃族零回归**：$elemMatch/$where/嵌套子文档/未知算子/排除模式——没有任何"SQL 不得静默缩小"的用例（1.4 的直接动机）；
2. **unwind 只断言行数**（len(rows)==7），不校验 tags 列是否为元素值——P0-05 因此漏网；
3. **累加器仅测 $sum:1**：$first/$last/$push/$stdDev* 生成的非法 SQL 无任何执行断言；
4. **无错误路径/元数据测试**：非法阶段值、未知阶段 warnings、convert_single_stage 吞错；
5. **CLI 零覆盖**：三种输入、退出码、入口点；
6. **执行层比对弱**：复杂管道只断言"非空"，demo 的 n=8/2 错误无任何用例可捕获。

补齐顺序建议：先为批次 1 的每个 P0 写"修复前失败、修复后通过"的回归用例（TDD 式固化），再铺量。

---

## 五、附录：问题索引与原始报告对照

统一编号 ↔ 三份原始审计报告的编号映射（详见各任务 output）：

| 统一编号 | 来源（core-analyst t1 / stage-analyst t2 / edge-analyst t3） |
|----------|-------------------------------------------------------------|
| P0-01 | C-4/D-2 + M-2 + S-09/S-10 + L-02 |
| P0-02 | X-3 + M-1 + S-13 |
| P0-03 | L-1 + S-25 |
| P0-04 | S-01 + L-4 |
| P0-05 | UW-1 + S-02 |
| P0-06 | S-03 + UW-5 |
| P0-07 | S-04 |
| P0-08 | M-3/M-7 + S-05/S-07 |
| P0-09 | D-03 |
| P0-10 | D-01/D-02/D-04 |
| P1-01~03 | X-1/LI-4/CT-1 + X-2/S-28/PR-9 + S-21 |
| P1-04 | C-1（保留字部分） |
| P1-05~08 | G-1/G-2/PR-4 + S-14~S-17 |
| P1-09 | C-3 + S-20 |
| P1-10 | M-4/M-5 + S-06/S-12 |
| P1-11 | M-9/UW-3/SB-2/S-5 |
| P1-12 | SB-1 |
| P1-13~15 | M-7/X-4/X-5/M-6/M-8 + S-08/S-11 |
| P1-16 | UW-2~UW-6 + S-23/S-24 |
| P1-17 | AF-1 |
| P1-18/19 | PR-5/PR-6 |
| P1-20 | PR-1~PR-3 + S-19 |
| P1-21 | L-2/L-3/L-7 + S-22 |
| P1-22 | G-5/X-6/AF-2 + L-01 |
| P1-23 | B-01~B-04/B-07 |
| P1-24 | S-32/D-3 |
| P2-01~19 | C-5~C-9/D-1/D-4/D-5/R-1/R-2/V-1~V-4/M-1/M-2/P-1~P-3 + PR-7~PR-13/S-2~S-4/SB-2~3/CT-2~3/LI-1~3/X-3~X-7 + T-06/B-03~B-06/B-08 + V-01~V-06/S-26~S-37 |

**问题统计**：P0 × 10（安全 1、null 语义 1、lookup 2、unwind 2、match 静默丢弃 2、示例门面 2）；
P1 × 24；P2 × 19 组（展开约 60 小项）。合计去重后 **53 个独立问题簇、覆盖全部 14 个源文件模块**。

> 报告完。建议立即启动批次 1（7 个步骤，全部有明确验证方式），并在 CI 中加入"demo/pipeline.json 冒烟 + 注入载荷回归"两道门禁。
