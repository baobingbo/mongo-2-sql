"""
Query Block Module

单一 SQL 查询块拼装器。把 SELECT / FROM / JOIN / WHERE / GROUP BY / HAVING /
ORDER BY / LIMIT / OFFSET 的拼装收敛为一份，供 ``RenderContext.to_sql`` 与各个
CTE 阶段的 ``build_cte_sql`` 共用，消除多处散落的重复拼装逻辑（也是 P0-3 类
「漏加 joins_sql」遗漏 bug 的结构性根因——统一走 QueryBlock 后无法再漏）。

设计要点：
- QueryBlock 只负责拼装，不持有任何方言逻辑；方言差异已在表达式解析阶段
  注入到 select_columns / where_conditions 等字符串片段中。
- render() 输出的空白风格与重构前 ``RenderContext.to_sql`` 完全一致；测试套件
  用 ``norm()`` 折叠空白做断言，因此 CTE 内部风格统一为主查询风格不影响任何断言。
"""

from dataclasses import dataclass, field
from typing import Any

from ..dialects.base import SQLDialect
from ..dialects.sqlite import SQLiteDialect


@dataclass
class QueryBlock:
    """一个 SQL 查询块的拼装单元（不含 WITH 子句）。"""

    select_columns: list[str] = field(default_factory=list)
    select_distinct: bool = False

    from_table: str = ""
    from_alias: str = ""
    joins: list[dict[str, Any]] = field(default_factory=list)

    where_conditions: list[str] = field(default_factory=list)

    group_by_columns: list[str] = field(default_factory=list)
    having_conditions: list[str] = field(default_factory=list)

    order_by_columns: list[tuple[str, str]] = field(default_factory=list)

    limit_value: int | None = None
    offset_value: int | None = None

    #: 目标方言（用于 LIMIT/OFFSET 等方言相关子句拼装）
    dialect: SQLDialect = field(default_factory=SQLiteDialect)

    #: 本块是否为聚合查询（即使 GROUP BY 为空 —— 如 $group _id:null 全局聚合）。
    #: 聚合块上的上游 $sort/$limit/$skip 必须用派生表下推到聚合之前。
    is_aggregation: bool = False

    @classmethod
    def from_context(
        cls,
        context: Any,
        *,
        from_table: str | None = None,
        from_alias: str | None = None,
    ) -> "QueryBlock":
        """
        从 ``RenderContext`` 复制查询块字段。

        CTE 阶段需要把 FROM 覆盖为原始表名（``original_from_table``），
        因此提供 ``from_table`` / ``from_alias`` 关键字参数覆盖。
        """
        return cls(
            select_columns=list(context.select_columns),
            select_distinct=context.select_distinct,
            from_table=from_table if from_table is not None else context.from_table,
            from_alias=from_alias if from_alias is not None else context.from_alias,
            joins=list(context.joins),
            where_conditions=list(context.where_conditions),
            group_by_columns=list(context.group_by_columns),
            having_conditions=list(context.having_conditions),
            order_by_columns=list(context.order_by_columns),
            limit_value=context.limit_value,
            offset_value=context.offset_value,
            dialect=getattr(context, 'dialect', None) or SQLiteDialect(),
        )

    def render(self) -> str:
        """
        渲染查询块为 SQL 字符串。

        子句顺序与空白风格与重构前 ``RenderContext.to_sql`` 保持一致：
        SELECT -> FROM -> JOIN -> WHERE -> GROUP BY -> HAVING -> ORDER BY -> LIMIT -> OFFSET。
        """
        parts: list[str] = []

        # SELECT
        select_clause = "SELECT"
        if self.select_distinct:
            select_clause += " DISTINCT"
        if self.select_columns:
            select_clause += "\n " + ",\n    ".join(self.select_columns)
        else:
            select_clause += " *"
        parts.append(select_clause)

        # FROM
        from_table = self.from_table
        from_alias = self.from_alias
        joins = self.joins
        where_conditions = self.where_conditions
        order_by_columns = self.order_by_columns
        limit_value = self.limit_value
        offset_value = self.offset_value

        if from_table:
            # 分组 + 上游位置语义：$sort/$limit/$skip 必须作用于分组前的行，
            # 而 SQL 的 ORDER BY/LIMIT 只能放在 GROUP BY 之后 —— 用派生表下推。
            if (
                (self.group_by_columns or self.is_aggregation)
                and (order_by_columns or limit_value is not None or offset_value is not None)
            ):
                inner = QueryBlock(
                    select_columns=["*"],
                    from_table=from_table,
                    from_alias=from_alias,
                    joins=joins,
                    where_conditions=where_conditions,
                    order_by_columns=order_by_columns,
                    limit_value=limit_value,
                    offset_value=offset_value,
                    dialect=self.dialect,
                ).render()
                alias = from_alias or "sub"
                from_clause = f"FROM ({inner}) AS {alias}"
                joins = []
                where_conditions = []
                order_by_columns = []
                limit_value = None
                offset_value = None
            else:
                from_clause = f"FROM {from_table}"
                if from_alias:
                    from_clause += f" AS {from_alias}"
            parts.append(from_clause)

        # JOINs
        for join in joins:
            join_clause = f"{join['type']} JOIN {join['table']}"
            if join["alias"]:
                join_clause += f" AS {join['alias']}"
            # CROSS JOIN 不带 ON 子句
            if join["type"].upper() != "CROSS" and join.get("condition"):
                join_clause += f" ON {join['condition']}"
            parts.append(join_clause)

        # WHERE（统一添加 1=1 作为第一个条件）
        if where_conditions:
            all_conditions = ["1=1\n"] + where_conditions
            where_clause = "WHERE " + " AND ".join(all_conditions)
            parts.append(where_clause)

        # GROUP BY
        if self.group_by_columns:
            group_clause = "GROUP BY " + ",\n".join(self.group_by_columns)
            parts.append(group_clause)

        # HAVING
        if self.having_conditions:
            having_clause = "HAVING " + " AND \n".join(self.having_conditions)
            parts.append(having_clause)

        # ORDER BY
        if order_by_columns:
            order_parts = [f"{col} {dir}" for col, dir in order_by_columns]
            order_clause = "ORDER BY " + ",\n".join(order_parts)
            parts.append(order_clause)

        # LIMIT / OFFSET（按方言拼装：OFFSET 单独出现时 SQLite/MySQL 需要补 LIMIT）
        limit_clause = self.dialect.limit_offset(limit_value, offset_value)
        if limit_clause:
            parts.append(limit_clause)

        return "\n".join(parts)
