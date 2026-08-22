"""
Count Stage Processor Module

处理 MongoDB $count 阶段，对应 SQL 的 COUNT(*) 聚合。
"""

from typing import Any

from ...core.cte_stage_base import CTEStageProcessor
from ...core.query_block import QueryBlock
from ...core.stage_base import RenderContext


class CountStage(CTEStageProcessor):
    """
    Count 阶段处理器。

    将 MongoDB $count 阶段转换为一次全局聚合，输出单行单列结果。

    示例:
        MongoDB: { $count: "total" }
        SQL: WITH cte_1 AS (SELECT COUNT(*) AS total FROM users AS t)
             SELECT * FROM cte_1 AS t
    """

    def __init__(self):
        """初始化 Count 阶段处理器。"""
        super().__init__('$count')

    def process(self, stage_value: Any, context: RenderContext) -> None:
        """
        处理 $count 阶段。

        Args:
            stage_value: 输出字段名（非空字符串，且不能包含 '.' 或以 '$' 开头）
            context: 渲染上下文

        Raises:
            ValueError: 阶段值非法时抛出
        """
        if not isinstance(stage_value, str) or not stage_value.strip():
            raise ValueError("$count stage value must be a non-empty string")

        field_name = stage_value.strip()

        if field_name.startswith('$') or '.' in field_name:
            raise ValueError("$count field name must not start with '$' or contain '.'")

        # $count 是终结型聚合，必须落到 CTE 中，
        # 否则后续阶段无法在同一层 SELECT 上继续引用聚合结果。
        self.process_with_cte(stage_value, context, self.build_cte_sql)

    def should_use_cte(self, stage_value: Any, context: RenderContext) -> bool:
        """
        判断是否应该使用 CTE 来处理此 $count 阶段。

        Args:
            stage_value: 阶段值
            context: 渲染上下文

        Returns:
            是否使用 CTE
        """
        # $count 涉及聚合，总是使用 CTE
        return True

    def build_cte_sql(self, stage_value: Any, context: RenderContext,
                      original_from_table: str, original_from_alias: str) -> str:
        """
        构建 $count CTE 的 SQL 内容。

        Args:
            stage_value: 输出字段名
            context: 渲染上下文
            original_from_table: 原始表名
            original_from_alias: 原始表别名

        Returns:
            CTE SQL 内容
        """
        field_name = stage_value.strip()

        # 统一由 QueryBlock 拼装：JOIN / WHERE 必须随查询固化进内层 CTE，
        # 否则上游 CTE 已丢弃相关列会报 no such column（这正是原 P0-3 的根因）。
        # 收敛到单一拼装器后，这类「漏加 joins_sql」的遗漏 bug 在结构上已不可能再发生。
        return QueryBlock(
            select_columns=[
                f"COUNT(*) AS {context.dialect.quote_ident_smart(field_name)}"
            ],
            from_table=original_from_table,
            from_alias=original_from_alias,
            joins=list(context.joins),
            where_conditions=list(context.where_conditions),
            # 上游 $sort/$limit/$skip 的位置语义固化进 CTE 内层：
            # COUNT 统计的是进入 $count 阶段（即截断之后）的文档数
            order_by_columns=list(context.order_by_columns),
            limit_value=context.limit_value,
            offset_value=context.offset_value,
            dialect=context.dialect,
        ).render()

    def validate(self, stage_value: Any) -> bool:
        """
        验证 $count 阶段值。

        Args:
            stage_value: 阶段值

        Returns:
            是否有效
        """
        if not isinstance(stage_value, str) or not stage_value.strip():
            return False

        field_name = stage_value.strip()
        return not field_name.startswith('$') and '.' not in field_name
