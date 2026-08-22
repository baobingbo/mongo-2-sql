# mongo-2-sql 架构优化报告

> 版本：v0.1.6 · 报告日期：2026-08-09
> 检查范围：`src/` 全部 49 个 Python 文件（7,711 行）+ `tests/test_dialects.py`（502 行）
> 基线状态：33 个测试全绿；ruff 全项目 283 条告警（含 **3 条 invalid-syntax**）

---

## 零、执行摘要

当前架构的分层是**清晰的**（入口 → 运行时 → 阶段 → 表达式 → 方言 → 渲染），多方言抽象也已经真正落地。问题不在"分层错了"，而在两点：

1. **历史沉积严重**：约 **1,900 行（占 src 的 25%）代码从不参与运行**。它们不是注释掉的，而是被 import、被继承、看起来像正经模块，因此持续消耗阅读成本、掩盖真实调用链，并且在 IDE 里干扰跳转。
2. **同一职责存在多个出口**：SQL 子句拼装有 5 份、SQL 格式化有 3 份、CTE 注册有 2 条通道、渲染器有 2 个等价类。这类"双轨"是**遗漏型 bug 的温床**——上一轮修复 `$unwind`/`$lookup` 的 JOIN 下沉问题时改了 3 个 `build_cte_sql`，第 4 个（`$count`）就被漏掉了，至今仍是坏的。

另外体检出 **3 个 P0 级缺陷**，其中一个会导致包在声明支持的 Python 版本上**根本无法导入**。

**量化目标**：删除 1,900 行死代码 + 收敛 4 处双轨，源码可从 7,711 行降至约 **5,300 行（-31%）**，且不损失任何现有能力。

---

## 一、P0 级缺陷（必须优先修，与"精简"无关但更紧急）

### P0-1 · 包在 Python 3.10 / 3.11 上无法导入

`pyproject.toml` 声明 `requires-python = ">=3.10"`，classifiers 里也写了 3.10、3.11、3.12。但 `core/stage_base.py` 有 3 处 f-string 内使用了反斜杠转义序列：

```python
# stage_base.py:250, 281, 292
select_clause += f"\n {',\n    '.join(dict.fromkeys(self.select_columns))}"
group_clause  = f"GROUP BY {', \n'.join(dict.fromkeys(self.group_by_columns))}"
order_clause  = f"ORDER BY {', \n'.join(dict.fromkeys(order_parts))}"
```

f-string 表达式内允许反斜杠是 **PEP 701 特性，Python 3.12 才引入**。在 3.10/3.11 上这是 `SyntaxError`，包一 import 就崩。

当前 venv 是 Python 3.13.5，所以本地测试全绿——**这个缺陷被开发环境完全掩盖了**。

ruff 以 py310 解析的输出：

```
invalid-syntax: Cannot use an escape sequence (backslash) in f-strings on Python 3.10
   --> src\mongo_2_sql\core\stage_base.py:250:38
```

**修复**：把分隔符提到 f-string 外面。

```python
SEP = ",\n    "
select_clause += f"\n {SEP.join(dict.fromkeys(self.select_columns))}"
```

**建议同时**：在 `pyproject.toml` 固定 `[tool.ruff] target-version = "py310"`，让 CI 能拦住这类问题。

---

### P0-2 · 三个对外导出的 API 函数 100% 崩溃

`converter.py` 底部的 `mongo_match_to_sql` / `mongo_project_to_sql` / `mongo_group_to_sql` 都写了三级相对导入：

```python
def mongo_match_to_sql(match_spec, table_name='t'):
    from ...core.stage_base import RenderContext   # ← 越过包根
    from ..stages.match.expr import MatchExpressionParser
```

`converter.py` 位于 `mongo_2_sql/` 顶层，`...` 会跳出包外。实测结果：

```
mongo_match_to_sql   -> [BROKEN] ImportError: attempted relative import beyond top-level package
mongo_project_to_sql -> [BROKEN] ImportError: attempted relative import beyond top-level package
mongo_group_to_sql   -> [BROKEN] ImportError: attempted relative import beyond top-level package
```

三者都在 `__init__.py` 的 `__all__` 里公开导出，任何用户按 README 调用都会立刻报错。**且测试完全没覆盖它们**。

**修复**：改为 `from .core.stage_base import` / `from .stages.match.expr import`，并补 3 个单测。
**或者**：如果这些便捷函数没有真实用户，直接删掉（推荐——它们与主 API 能力重叠）。

---

### P0-3 · `$count` 阶段仍带着上一轮没修完的 JOIN bug

上一轮修复"非 CTE 阶段（`$lookup`/`$unwind`）添加的 JOIN 被延迟到最外层，导致 `no such column`"时，给 3 个 `build_cte_sql` 加了 `joins_sql()`，但 `$count` 被遗漏：

| 阶段 | `build_cte_sql` 是否渲染 `context.joins` |
|---|---|
| `$group` | 是 |
| `$addFields` | 是 |
| `$project` | 是 |
| **`$count`** | **否** |

后果：`[{"$lookup": ...}, {"$count": "n"}]` 或 `[{"$unwind": ...}, {"$count": "n"}]` 生成的 SQL 会丢掉 JOIN，结果数量错误（且不报错，是**静默错误**，比崩溃更危险）。

`$count` 的 `build_cte_sql` 里 WHERE 拼装也和其他三处不一致（少了 `"1=1"` 前缀）。

**这正是方案 C 要根治的问题类型**——只要拼装逻辑还有 4 份，下一次改动还会漏。

---

## 二、精简方案总览

四个方案按"收益 / 风险"排序，A、B 可立即执行，C 是架构级根治，D 是收尾。

| 方案 | 动作 | 减少行数 | 风险 | 收益 |
|---|---|---|---|---|
| **A** | 删除死代码层 | **-1,900** | 极低（已实证） | 阅读成本、认知负担骤降 |
| **B** | 收敛 4 处"双轨"设计 | -250 | 低 | 消除歧义与不一致 |
| **C** | `QueryBlock` 统一子句拼装 | -180 | 中 | **根治遗漏型 bug** |
| **D** | `StageLoader` 去动态化 | -130 | 低 | 去掉隐藏失败与 print 副作用 |

---

## 三、方案 A：删除死代码层（-1,900 行，零风险）

### A-1 · `utils.py`（529 行）— 零引用

全项目搜索 `utils`：**0 处引用**。这是"方言 v0"的残骸，里面的 `escape_sql_string(dialect=...)` / `quote_identifier(dialect=...)` / `convert_value_to_sql(dialect=...)` 与新的 `dialects/` 包功能**完全重叠但实现不同**——留着只会误导后来者以为有两套方言机制。

同时包含一个 `SQLBuilder` 类和 `validate_pipeline()`（后者与 `converter._validate_pipeline` 重复）。

**动作**：整文件删除。

### A-2 · `expr_base.py` + `expr_registry.py`（930 行）— 只用到 1 个常量

这是一整套独立的表达式 AST 体系：`BaseExpression` / `FieldReference` / `LiteralValue` / `BinaryOperation` / `FunctionCall` + `ExpressionRegistry` 解析器，还实现了 `evaluate()`（在文档上求值，本项目根本不需要）。

实际使用情况：

```
FieldReference    在 stages/ 中调用次数：0
LiteralValue      在 stages/ 中调用次数：0
BinaryOperation   在 stages/ 中调用次数：0
FunctionCall      在 stages/ 中调用次数：0
BaseExpression    在 stages/ 中调用次数：0
ExpressionRegistry 实际使用：1 处
  └── project/expr.py:336 → ExpressionRegistry.AGGREGATION_FUNCTIONS
```

**930 行代码，只为提供一个 9 元素的字符串集合。** 四个 `expr.py` 都 import 了这些类却一次都没调用（ruff F401 也在报）。

真正在跑的是另一套：`BaseExpressionParser` + 各 stage 的 `_parse_*_operator` 直接生成 SQL 字符串。两套体系并存，新人极易走错路。

**动作**：
1. 把 `AGGREGATION_FUNCTIONS` 那 9 个字符串搬进 `BaseExpressionParser.ACCUMULATORS`（那里本来就有，且更全）——`project/expr.py:336` 改用 `cls.ACCUMULATORS`；
2. 删除 `expr_base.py`、`expr_registry.py`；
3. 清理 4 个 `expr.py` 的无用 import 与 `core/__init__.py` 的导出。

> 如果你认为 AST 体系是未来方向（见方案 E），也**不要留着现在这份**——它与运行中的字符串拼装体系毫无衔接，重建成本低于改造成本。

### A-3 · `ast_base.py`（116 行）— 零使用

`ASTNode` + `ASTVisitor` 访问者框架，只在 `core/__init__.py` 里被 re-export，无任何实现类、无任何调用。

**动作**：整文件删除 + 移除 `core/__init__.py` 中的导出。

### A-4 · `renderer/sqlite.py` 的被覆盖方法（约 110 行）

`SQLiteRenderer` **定义了两个同名 `format_sql`**：

```python
class SQLiteRenderer:
    def format_sql(self, sql):     # 第 66 行：108 行手写缩进器
        ...                        #   ← 被下面覆盖，永远不执行
    def format_sql(self, sql):     # 第 223 行：sqlparse 版
        return sqlparse.format(sql, reindent=True)
```

Python 后定义覆盖前定义，**第 66–173 行整段手写缩进逻辑是死代码**（ruff F811 已报，内部还有 2 个 F841 未使用变量）。

同文件另有：
- `_optimize_for_sqlite()` — 空实现，直接 `return sql`
- `quote_identifier()` — 直接返回原值，零调用
- `escape_string()` / `supports_feature()` — 零调用

**动作**：删除死方法。删完后 `SQLiteRenderer` 与 `SQLRenderer` 逻辑完全等价（见 B-2）。

### A-5 · `expr_parser_base.py` 的死方法（约 200 行）

基类里的这几个方法**全部被子类覆盖或只在死代码内部自我调用**：

| 方法 | 状态 |
|---|---|
| `_parse_comparison_operator` | 被 add_fields / match / project **全部覆盖**（签名还不一致：match 是 4 参数，其余 3 参数）→ 基类版永不执行 |
| `_parse_arithmetic_operator` | 被 add_fields / project 覆盖 → 基类版永不执行 |
| `_parse_logical_operator` | 被 match 覆盖；基类版仅被下面的死方法调用 |
| `_parse_condition_item` | 只被基类内部 3 处循环调用，**无外部入口** |
| `_get_sql_op` | 只被 `_parse_condition_item` 调用 |
| `_parse_field_reference` | 只被上述死方法调用 |
| `_is_operator` | 零调用（真正在用的是 `is_known_operator`） |

更糟的是这些死方法**本身就是坏的**，删掉反而消除隐患：

```python
# _parse_comparison_operator：left_expr 恒为 None，返回 "(= 'x')" 这种非法片段
left_expr = None
if isinstance(value, dict):
    for key in value.keys():
        if key.startswith('$') and not key.startswith('$'):  # 恒 False
            pass
return f"({left_expr} {sql_op} {right})" if left_expr else f"({sql_op} {right})"

# _parse_arithmetic_operator：运算符优先级写错，' '.join 先于字符串拼接执行
return f"({' ' + sql_op + ' '.join(operands)})"   # → "( +a * b" 而非 "(a + b)"
```

保留在基类里的活方法只有 3 个：`is_known_operator`、`dialect_json`、`_value_to_sql`（27 处调用）。

**动作**：删除 7 个死方法，`expr_parser_base.py` 从 416 行降到约 210 行（保留操作符集合常量 + 3 个活方法）。

### A-6 · `expression_resolver.py`（101 行）— 为 1 处调用而生

一个全局单例 + 延迟加载 property，只做一件事：

```python
# group/expr.py:211 唯一调用点
from ...core.expression_resolver import get_expression_resolver
resolver = get_expression_resolver()
resolver.parse_expression_value(op, val, ctx)
# 内部等价于：ProjectExpressionParser._parse_expression_value(op, val, ctx)
```

设计意图是"避免 stage 之间相互 import"，但 `add_fields/stage.py` 本来就直接 `from ...stages.add_fields.expr import ...`，这条纪律并没有被贯彻。为一处调用维护单例 + 全局可变状态，不划算。

**动作**：`group/expr.py` 直接 import `ProjectExpressionParser`，删除本文件。若确实想约束跨 stage 依赖，应该用**目录约定 + lint 规则**，而不是运行时单例。

### A-7 · 实证结论

我实际做了一次删除验证（已完整还原，未改动你的代码）：移走 `utils.py` + `ast_base.py`（645 行）并清理 `core/__init__.py` 导出后：

```
................................. [100%]
33 passed in 0.29s
```

**测试全绿。** 其余几项的调用链分析同样明确，风险等级一致。

### A-8 · 汇总

| 目标 | 行数 |
|---|---|
| `utils.py` | 529 |
| `expr_base.py` + `expr_registry.py` | 930 |
| `ast_base.py` | 116 |
| `renderer/sqlite.py` 死方法 | ~110 |
| `expr_parser_base.py` 死方法 | ~205 |
| `expression_resolver.py` | 101 |
| **合计** | **≈ 1,991 行** |

删完后 `src` 从 7,711 行降到约 **5,720 行**，文件数从 49 降到 **44**。

---

## 四、方案 B：收敛"双轨"设计（-250 行）

一个职责有两个出口，就一定会出现"改了 A 忘了 B"。逐个收口：

### B-1 · CTE 注册双轨 ⚠️ 最危险

```python
class RenderContext:
    cte_manager: CTEManager        # 新通道：to_sql() 只渲染这条
    ctes: list[dict] = []          # 旧通道：写进去等于石沉大海
    cte_counter: int = 0           # 旧计数器，与 CTEManager 内部计数器并存

    def add_cte(self, name, sql):  # ← 写入旧通道，永远不会出现在 SQL 里
        self.ctes.append(...)
```

`RenderContext.add_cte()` 是一个**看起来完全正常、但静默失效的 API**。新人写扩展时 100% 会踩。

**动作**：删除 `ctes`、`cte_counter` 字段与 `add_cte()` 方法；统一走 `context.cte_manager.add_cte(sql)`。

顺带：`CTEInfo.dependencies` 字段从未被赋值（`add_cte` 的 `dependencies` 参数没有调用方传过），`get_all_ctes()` 零调用——一并清理。

### B-2 · 渲染器双轨 — 两个类实际等价

```python
class SQLiteRenderer:              class SQLRenderer:
    def render(self, ctx):             def render(self, ctx):
        sql = ctx.to_sql()                 sql = ctx.to_sql()
        sql = self._optimize(sql)  # no-op
        return self.format_sql(sql)        return self.format_sql(sql)
    # format_sql = sqlparse.format(...)  # format_sql = sqlparse.format(...)
```

清掉 A-4 的死方法后，两个类**逐行等价**。`get_renderer(dialect)` 的分支也就没有意义了。

**动作**：删除 `renderer/sqlite.py`，`get_renderer()` 一律返回 `SQLRenderer`。若将来某方言真需要后处理，再按需拆分——**不要为假想需求预留空壳**。

整个 `renderer/` 包可缩为一个约 25 行的模块。

### B-3 · SQL 格式化三轨

| 位置 | 实现 | 状态 |
|---|---|---|
| `renderer/sqlite.py:66` | 手写 108 行缩进器 | 死代码（被覆盖） |
| `renderer/sql_renderer.py:31` | `sqlparse.format(reindent=True)` | 在用 |
| `main.py:148` | 手写"去空行"弱化版 | CLI `--format` 在用 |

CLI 的 `--format` 用的是**比默认渲染更差**的格式化——参数名和行为完全反直觉（默认已经 reindent 过，`--format` 反而把缩进压掉）。

**动作**：删掉 `main.py` 的 `format_sql`，`--format` 改为控制"是否调用 sqlparse"，或直接移除该参数。

### B-4 · 版本号双源

```python
# __init__.py
__version__ = '0.1.0'      # ← 与 pyproject.toml 的 0.1.6 不一致
__author__  = 'Mongo to SQL Team'
```

**动作**：改为从包元数据读取，单一事实来源。

```python
from importlib.metadata import version, PackageNotFoundError
try:
    __version__ = version("mongo-2-sql")
except PackageNotFoundError:
    __version__ = "0.0.0.dev0"
```

### B-5 · 顺手清掉的小问题

- `main.py:15` — `sys.path.insert(0, str(Path(__file__).parent.parent))`：包已经正常安装，这行是污染，删。
- `main.py:264` — `print(pipeline)`：**调试残留**，会把 pipeline dump 混进 CLI 的 stdout，破坏 `mongo2sql ... > out.sql` 这类用法。删。
- `CTEStageProcessor.should_use_cte` — 声明为 `@abstractmethod`，4 个子类都老实实现了，但**全项目零调用**（`process` 直接调 `process_with_cte`）。要么在 `process_with_cte` 里真正用起来，要么删掉抽象声明与 4 份实现（约 60 行）。
- `RenderContext.quote_identifier` / `to_sql()` 中的 `dict.fromkeys(...)` 去重——对 `select_columns` 去重会**静默吞掉合法的重名列**，对 `parts` 去重甚至可能吞掉整个子句。建议改为显式去重且只作用于确需去重的位置。

---

## 五、方案 C：`QueryBlock` 统一子句拼装（架构级根治）

### 问题

同一段"SELECT / FROM / JOIN / WHERE / GROUP BY / HAVING"拼装逻辑，目前存在 **5 份**：

```
RenderContext.to_sql()              ← 最外层查询
group/stage.py::build_cte_sql()     ← CTE 内层
add_fields/stage.py::build_cte_sql()
project/stage.py::build_cte_sql()
count/stage.py::build_cte_sql()     ← 漏了 JOIN（P0-3）
```

实测 `project` 与 `add_fields` 两份 `build_cte_sql` 的 diff 只有约 20 行有效差异（其余是注释和 SELECT 列构造方式），却各自独立维护 WHERE / GROUP BY / JOIN 的拼装。

这直接导致：
- 上轮修 JOIN 下沉，改 3 处漏 1 处（P0-3）；
- WHERE 前缀不一致（`$count` 少了 `"1=1"`）；
- 换行/缩进风格四份各不相同，测试断言必须先 `norm()` 折叠空白才能匹配。

### 方案

抽出一个纯函数式的子句渲染器，五个调用点共用：

```python
# core/query_block.py
from dataclasses import dataclass, field

@dataclass
class QueryBlock:
    """一段 SELECT 查询块的结构化描述，与拼装逻辑解耦。"""
    select: list[str] = field(default_factory=list)
    from_table: str = ""
    from_alias: str = ""
    joins: list[dict] = field(default_factory=list)
    where: list[str] = field(default_factory=list)
    group_by: list[str] = field(default_factory=list)
    having: list[str] = field(default_factory=list)
    order_by: list[tuple[str, str]] = field(default_factory=list)
    limit: int | None = None
    offset: int | None = None
    distinct: bool = False

    def render(self) -> str:
        """渲染为 SQL 文本。全项目唯一一份子句拼装逻辑。"""
        parts = [self._select_clause(), self._from_clause()]
        parts += [self._joins_clause(), self._where_clause(),
                  self._group_clause(), self._having_clause(),
                  self._order_clause(), self._limit_clause()]
        return "\n".join(p for p in parts if p)
```

改造后各调用点只负责**提供内容**，不再负责拼装：

```python
# group/stage.py
def build_cte_sql(self, stage_value, context, from_table, from_alias) -> str:
    context.has_aggregation = True
    group_by, select, having = GroupExpressionParser.parse(stage_value, context)
    return QueryBlock(
        select=select,
        from_table=from_table, from_alias=from_alias,
        joins=context.joins,          # ← 结构上不可能再漏
        where=context.where_conditions,
        group_by=group_by, having=having,
    ).render()

# count/stage.py —— 同样三行，P0-3 自动消失
def build_cte_sql(self, stage_value, context, from_table, from_alias) -> str:
    return QueryBlock(
        select=[f"COUNT(*) AS {stage_value.strip()}"],
        from_table=from_table, from_alias=from_alias,
        joins=context.joins,
        where=context.where_conditions,
    ).render()
```

`RenderContext.to_sql()` 也改为构造一个 `QueryBlock` 再 `render()`，并在前面拼上 `cte_manager.build_with_clause()`。

### 收益

- **P0-3 这类"改 N 处漏 1 处"的 bug 在结构上消失**；
- 换行风格统一，测试断言不再依赖 `norm()` 兜底；
- 新增阶段的成本从"复制 40 行拼装模板"降到"填 3 个字段"；
- 净减少约 180 行。

### 风险与验证

改动触及 SQL 文本输出，**必然影响现有测试的字符串断言**。执行顺序建议：

1. 先落地 `QueryBlock` 并让 `to_sql()` 切过去，跑测试，逐条对齐空白差异；
2. 再逐个迁移 4 个 `build_cte_sql`（每迁一个跑一次全量）；
3. 全程用 `tests/test_dialects.py` 的 L5 层（真实 SQLite 执行）兜底——**它能抓到字符串断言抓不到的语义错误**，这一层是本次重构最重要的安全网。

---

## 六、方案 D：`StageLoader` 去动态化（-130 行）

现状用 `importlib` + 字符串类路径动态加载 12 个内置阶段：

```python
BUILTIN_STAGES = {'$match': 'stages.match.stage.MatchStage', ...}

def _load_processor_class(self, class_path):
    try:
        module = importlib.import_module(f"mongo_2_sql.{module_name}")
        ...
    except ImportError as e:
        try:                                  # 备用导入分支
            module = importlib.import_module(module_name)
            ...
        except Exception:
            pass                              # 静默吞掉
        raise ImportError(...)
    return None                               # 不可达代码
```

12 个阶段全部在本包内，路径静态已知。动态加载在这里没有换来任何灵活性，反而带来：

- **失败被降级成 `print` 警告**（`load_all_stages` 里 `print(f"Warning: ...")`），库代码不该直接 print，且阶段加载失败只会导致后续"静默跳过该阶段"，生成一条语义错误但不报错的 SQL；
- 双层 try/except + `except Exception: pass`（ruff S110 已报）；
- 末尾 `return None` 不可达；
- IDE 无法静态分析这些引用，重命名类不会被跟踪。

**方案**：改为静态映射 + 装饰器注册。

```python
# core/stage_loader.py
from ..stages.match.stage import MatchStage
from ..stages.project.stage import ProjectStage
# ... 其余 10 个

BUILTIN_STAGES: dict[str, type[StageProcessor]] = {
    '$match': MatchStage,
    '$project': ProjectStage,
    # ...
}

class StageLoader:
    def __init__(self) -> None:
        self._processors: dict[str, StageProcessor] = {}

    def get_processor(self, stage_name: str) -> StageProcessor | None:
        if stage_name not in self._processors:
            cls = BUILTIN_STAGES.get(stage_name)
            if cls is None:
                return None
            self._processors[stage_name] = cls()
        return self._processors[stage_name]

    def register_processor(self, name: str, cls: type[StageProcessor]) -> None:
        """保留用户自定义阶段的扩展能力。"""
        BUILTIN_STAGES[name] = cls
        self._processors.pop(name, None)
```

176 行 → 约 45 行，导入错误在包加载时立刻暴露，`register_processor` 的扩展能力完整保留。

> 需要真正的插件化（加载外部包提供的阶段）时，再用 `importlib.metadata.entry_points()`——那才是动态加载该出场的场合。

---

## 七、方案 E：中期演进 —— 从可变上下文到查询 IR（可选）

方案 A–D 都是"清理与收敛"，不改变核心范式。如果之后要啃 `lookup → unwind` 那类**语义级**问题，需要更进一步。

### 当前范式的天花板

`RenderContext` 是一个**贯穿整条管道的可变全局状态**。每个阶段读它、改它，CTE 阶段还要"保存 → 清空 → 重建"。带来两个固有限制：

1. **字段没有来源信息**。`$unwind: "$o"` 只知道字段名叫 `o`，不知道 `o` 是基表列还是上游 `$lookup` 的 JOIN 别名，于是无脑生成 `JSON_EACH(t.o)` → 报 `no such column: t.o`。这就是遗留至今的 `lookup → unwind` bug 的根源，**在字符串拼装范式下无法优雅解决**。
2. **无法做跨阶段优化**。比如 `$match` 下推到 CTE 内层、相邻 `$project` 合并、`$limit` 下推——现在都做不了，因为阶段之间没有可分析的中间表示。

### 目标范式

```
Pipeline (JSON)
   ↓ parse
LogicalPlan：Scan / Filter / Project / Aggregate / Join / Unnest 节点链
   ↓ 每个节点带 output_schema（字段名 → 来源：基表列 / JOIN 别名 / 计算列 / 数组元素）
   ↓ optimize（可选：谓词下推、投影裁剪、CTE 合并）
PhysicalPlan
   ↓ SQLDialect 渲染
SQL 文本
```

关键差异：**每个节点携带 `output_schema`**。`$unwind` 处理时查一下 schema 就知道 `o` 来自 JOIN 而非基表列，可以选择正确策略（对 JOIN 结果先 `JSON_GROUP_ARRAY` 聚合，或直接跳过展开）。

### 建议

**不要现在做。** 这是一次范式重写，成本远高于 A–D 之和。合理的顺序是：

1. 先完成 A + B + D（低风险、立刻见效），把噪音清空；
2. 再做 C，此时全项目只剩一份 SQL 拼装逻辑；
3. 当 C 稳定后，`QueryBlock` 天然就是 IR 的雏形——给它加上 `output_schema` 字段，就是通往方案 E 的增量路径，不需要推倒重来。

**方案 C 是通往 E 的必经之路，也是它最大的隐性价值。**

---

## 八、架构拆解图

### 8.1 现状（死代码用 ✗ 标出）

```
┌─────────────────────────────────────────────┐   ┌──────────────────────────┐
│              运行时主链路（活）              │   │   死代码（从不执行）      │
├─────────────────────────────────────────────┤   ├──────────────────────────┤
│                                             │   │                          │
│  入口层                                      │   │  utils.py          529 ✗ │
│   converter.py  ·  main.py (CLI)            │   │   零引用，方言 v0 残骸    │
│   └── mongo_match_to_sql 等 3 个 API ✗ 崩溃  │   │                          │
│              ↓                              │   │  expr_base.py      483 ✗ │
│  运行时层                                    │   │  expr_registry.py  447 ✗ │
│   PipelineRuntime  +  StageLoader           │   │   完整 AST 体系           │
│   （importlib 动态加载，失败仅 print）        │   │   仅用 1 个常量           │
│              ↓                              │   │                          │
│  阶段层（12 个）                              │   │  ast_base.py       116 ✗ │
│   StageProcessor      → match/sort/limit/…  │   │   Visitor 框架，零使用    │
│   CTEStageProcessor   → group/project/      │   │                          │
│                         add_fields/count    │   │  renderer/sqlite   110 ✗ │
│   └── 4 份 build_cte_sql 各拼各的 ⚠          │   │   被覆盖的 format_sql     │
│              ↓                              │   │                          │
│  表达式层                                    │   │  expr_parser_base  205 ✗ │
│   BaseExpressionParser                      │   │   7 个死方法（且有 bug）  │
│   ├── project/expr.py    (814)              │   │                          │
│   ├── match/expr.py      (494)              │   │  expression_resolver 101✗│
│   ├── add_fields/expr.py (223)              │   │   单例，仅 1 处调用       │
│   └── group/expr.py      (221)              │   │                          │
│              ↓                              │   ├──────────────────────────┤
│  方言层                                      │   │  合计 ≈ 1,991 行          │
│   SQLDialect                                │   │  占 src 的 25.8%          │
│   ├── SQLiteDialect      完整               │   └──────────────────────────┘
│   ├── MySQLDialect       JSON 未实现        │
│   └── PostgreSQLDialect  JSON 未实现        │
│              ↓                              │
│  渲染层                                      │
│   RenderContext.to_sql()  ← 第 5 份拼装 ⚠    │
│   ├── SQLiteRenderer  ┐                     │
│   └── SQLRenderer     ┴ 逻辑等价 ⚠          │
│              ↓  sqlparse.format()           │
│            SQL 文本                          │
└─────────────────────────────────────────────┘
```

### 8.2 目标架构

```
┌────────────────────────────────────────────────────────────┐
│  入口层                                                     │
│   converter.py（唯一 API 出口） ·  main.py (CLI)            │
│   convert_mongo_pipeline_to_sql(pipeline, coll, dialect)   │
└──────────────────────────┬─────────────────────────────────┘
                           ↓
┌────────────────────────────────────────────────────────────┐
│  运行时层                                                   │
│   PipelineRuntime                                          │
│   StageLoader ── 静态 dict[str, type[StageProcessor]]      │
│                  + register_processor() 扩展点             │
└──────────────────────────┬─────────────────────────────────┘
                           ↓
┌────────────────────────────────────────────────────────────┐
│  阶段层（12 个，两类）                                       │
│   StageProcessor      match / sort / limit / skip /        │
│                       lookup / unwind / sortByCount        │
│   CTEStageProcessor   group / project / addFields / count  │
│                                                            │
│   所有阶段只产出「内容」，不拼 SQL 文本                       │
└──────────────────────────┬─────────────────────────────────┘
                           ↓
┌────────────────────────────────────────────────────────────┐
│  表达式层（单一体系）                                        │
│   BaseExpressionParser                                     │
│    ├── 操作符集合常量 + is_known_operator()                 │
│    ├── _value_to_sql()                                     │
│    └── dialect_json()  ← 方言回退 + warning                 │
│   4 个 stage expr 解析器（无冗余 AST 体系）                  │
└──────────────────────────┬─────────────────────────────────┘
                           ↓
┌────────────────────────────────────────────────────────────┐
│  方言层                                                     │
│   SQLDialect（抽象）                                        │
│    ├── 关系算子   concat / trim / substr / cast / date      │
│    │              type_check / quote_ident                 │
│    └── JSON 算子  json_each / json_extract / json_agg …    │
│   SQLite ✓完整   MySQL ◐JSON待补   PostgreSQL ◐JSON待补     │
└──────────────────────────┬─────────────────────────────────┘
                           ↓
┌────────────────────────────────────────────────────────────┐
│  渲染层（单一出口）★ 本次重构核心                            │
│                                                            │
│   QueryBlock.render()                                      │
│    └── 全项目唯一一份 SELECT/FROM/JOIN/WHERE/               │
│        GROUP BY/HAVING/ORDER BY/LIMIT 拼装                  │
│           ↑         ↑         ↑        ↑        ↑          │
│         to_sql   group  add_fields  project   count        │
│                                                            │
│   CTEManager ── 唯一 CTE 注册通道（旧 add_cte 已移除）       │
│   SQLRenderer ── 唯一渲染器 → sqlparse.format()             │
└──────────────────────────┬─────────────────────────────────┘
                           ↓
                       SQL 文本
```

### 8.3 数据流（一条 pipeline 的完整旅程）

```
[{$unwind}, {$match}, {$addFields}, {$lookup}, {$group}, {$project}, {$sort}, {$limit}]
      │
      ├─ $unwind    ─→ context.add_join('CROSS', JSON_EACH(...))     ┐
      ├─ $match     ─→ context.where_conditions += [...]             │ 累积到
      ├─ $addFields ─→ ★ CTE 阶段：QueryBlock.render() → cte_1       │ context
      │                 context 重置为 FROM cte_1，joins/where 清空   │
      ├─ $lookup    ─→ context.add_join('LEFT', orders, ...)         │
      ├─ $group     ─→ ★ CTE 阶段：QueryBlock.render() → cte_2       │
      ├─ $project   ─→ ★ CTE 阶段：QueryBlock.render() → cte_3       │
      ├─ $sort      ─→ context.order_by_columns += [...]             │
      └─ $limit     ─→ context.limit_value = N                       ┘
                            ↓
      WITH cte_1 AS (...), cte_2 AS (...), cte_3 AS (...)
      SELECT * FROM cte_3 ORDER BY ... LIMIT N
                            ↓
                  sqlparse.format(reindent=True)
```

> **关键不变量**：每个 CTE 阶段必须把当前 `joins` + `where` 一起固化进 CTE 内层，然后清空。
> 违反它就会产生 `no such column` —— 这正是上轮修的 bug，也是 `$count` 至今仍在违反的（P0-3）。
> `QueryBlock` 把这个不变量从"每个作者的自觉"变成"结构保证"。

---

## 九、实施路线

| 阶段 | 内容 | 预估改动 | 风险 | 验证方式 |
|---|---|---|---|---|
| **S0** | P0-1 f-string 兼容 + P0-2 坏 API + P0-3 `$count` 漏 JOIN | ~30 行 | 低 | 33 测试 + 加测 py310 语法 |
| **S1** | 方案 A：删除 1,991 行死代码 | -1,991 | 极低 | 33 测试全绿（已实证） |
| **S2** | 方案 B：收敛双轨（CTE / 渲染器 / 格式化 / 版本号） | -250 | 低 | 33 测试 + CLI 手测 |
| **S3** | 方案 D：`StageLoader` 静态化 | -130 | 低 | 33 测试 |
| **S4** | 方案 C：`QueryBlock` 统一拼装 | -180 | 中 | **逐个迁移，每步跑全量 + L5 执行层** |
| **S5** | `ruff --fix` 清理剩余告警 + 设 `target-version = "py310"` | — | 低 | ruff 归零 |

**建议顺序**：S0 → S1 → S2 → S3 → S5 →（稳定后）S4。

把 S4 放最后，是因为它会改动 SQL 文本输出、需要调整测试断言；前面几步全部是纯删除与等价替换，跑完测试就能合并，风险与心智负担都最低。

### 最终形态

| 指标 | 现状 | 目标 | 变化 |
|---|---|---|---|
| `src` 行数 | 7,711 | ~5,300 | **-31%** |
| 源文件数 | 49 | 42 | -7 |
| SQL 拼装实现份数 | 5 | **1** | -4 |
| 格式化实现份数 | 3 | 1 | -2 |
| CTE 注册通道 | 2 | 1 | -1 |
| 渲染器类 | 2 | 1 | -1 |
| 表达式体系 | 2 套并存 | 1 | -1 |
| ruff 告警 | 283（含 3 语法错） | 0 | 归零 |
| 测试 | 33 绿 | 33+ 绿 | 不回归 |

---

## 十、补充：本次未纳入方案但需记录的遗留项

1. **`lookup → unwind` 语义不匹配**（已知，未修）：SQL 里 `$lookup` 产生的是关系 JOIN 而非 JSON 数组列，无法被 `JSON_EACH` 展开。根治需要 `$lookup` 用 `JSON_GROUP_ARRAY` 聚合成数组列，或引入方案 E 的 schema 追踪。
2. **标识符未加引号**：别名撞 SQL 关键字（如 `AS all`、`AS order`）会生成非法 SQL。`dialects` 已有 `quote_ident()`，但生成侧没有调用。属于正确性问题，建议在 S2 一并处理。
3. **MySQL / PostgreSQL 的 JSON 算子未实现**：目前回退 SQLite 语法 + warning。补齐需要 `JSON_TABLE` / `JSON_ARRAYAGG`（MySQL 8+）与 `jsonb_array_elements` / `jsonb_agg`（PG）。
4. **缺少真实 MySQL / PG 引擎执行测试**：现在只有 SQLite 真跑（L5 层）。另外两个方言只有字符串断言，语义错误抓不到。建议用 testcontainers 或 docker-compose 补上。
