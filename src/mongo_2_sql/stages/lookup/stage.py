"""
Lookup Stage Processor Module

处理 MongoDB $lookup 阶段，对应 SQL 的 JOIN 操作。
"""

import re
from typing import Any

from ...core.stage_base import RenderContext, StageProcessor


class LookupStage(StageProcessor):
    """
    Lookup 阶段处理器。
    
    将 MongoDB $lookup 阶段转换为 SQL JOIN 子句。
    
    示例:
        MongoDB: { 
            $lookup: { 
                from: "orders", 
                localField: "_id", 
                foreignField: "customerId", 
                as: "orders" 
            } 
        }
        SQL: LEFT JOIN orders AS orders ON t._id = orders.customerId
        
        MongoDB: {
            $lookup: {
                from: "comments",
                let: { post_id: "$_id" },
                pipeline: [
                    { $match: { $expr: { $eq: ["$postId", "$$post_id"] } } }
                ],
                as: "comments"
            }
        }
        SQL: 使用子查询或 CTE 实现
    """
    
    def __init__(self):
        """初始化 Lookup 阶段处理器。"""
        super().__init__('$lookup')
    
    def process(self, stage_value: Any, context: RenderContext) -> None:
        """
        处理 $lookup 阶段。
        
        Args:
            stage_value: Lookup 规范字典
            context: 渲染上下文
        """
        if not isinstance(stage_value, dict):
            raise ValueError("$lookup stage value must be a document")
        
        # 检查是否是管道式 $lookup
        if 'pipeline' in stage_value:
            self._process_pipeline_lookup(stage_value, context)
        else:
            self._process_simple_lookup(stage_value, context)
    
    def _process_simple_lookup(self, lookup_spec: dict[str, Any], context: RenderContext) -> None:
        """
        处理简单的等值连接 $lookup。
        
        Args:
            lookup_spec: Lookup 规范
            context: 渲染上下文
        """
        from_table = lookup_spec.get('from')
        local_field = lookup_spec.get('localField')
        foreign_field = lookup_spec.get('foreignField')
        as_field = lookup_spec.get('as')
        
        if not from_table or not isinstance(from_table, str):
            raise ValueError("$lookup requires a 'from' string field")
        for name, val in (('localField', local_field), ('foreignField', foreign_field), ('as', as_field)):
            if not val or not isinstance(val, str):
                raise ValueError(f"$lookup requires a '{name}' string field")
        for name, val in (('localField', local_field), ('foreignField', foreign_field)):
            if '.' in val:
                raise ValueError(f"$lookup '{name}' does not support dotted paths: {val!r}")
        
        # 生成 JOIN 别名（安全引用）
        join_alias = context.dialect.quote_ident_smart(as_field)
        
        # 构建 JOIN 条件
        join_condition = (
            f"{context.quote_field(local_field)} = "
            f"{context.dialect.quote_ident_smart(f'{join_alias}.{foreign_field}')}"
        )
        
        # 添加 LEFT JOIN
        # 注意：简单形式把匹配文档摊平为行（1:1 语义）。若外键 1:N，
        # 结果行数会相乘 —— 与 MongoDB 的"匹配文档存入数组"不同，
        # 多对多场景请使用 pipeline 形式（长期路线：数组聚合）。
        context.add_join('LEFT', context.dialect.quote_ident_smart(from_table), join_alias, join_condition)
    
    def _process_pipeline_lookup(self, lookup_spec: dict[str, Any], context: RenderContext) -> None:
        """
        处理管道式 $lookup（使用子查询 CTE）。

        将子管道作为 CTE 输出，并基于 let 变量与子管道中的 $expr 等值条件
        重建外层的 JOIN ON 关联条件。
        """
        from_table = lookup_spec.get('from')
        let_vars = lookup_spec.get('let', {})
        pipeline = lookup_spec.get('pipeline', [])
        as_field = lookup_spec.get('as')

        if not from_table:
            raise ValueError("$lookup requires 'from' field")
        if not as_field:
            raise ValueError("$lookup requires 'as' field")

        # 解析 let 变量 -> 外层字段（值必须是 "$field" 字段引用）
        let_map = {}
        for var_name, var_expr in let_vars.items():
            if not isinstance(var_expr, str) or not var_expr.startswith('$'):
                raise ValueError(
                    f"$lookup let variable '{var_name}' must be a field reference "
                    f"like '$field', got: {var_expr!r}"
                )
            let_map[var_name] = var_expr[1:]

        # 子管道里的 $match/$expr 等值条件就是 JOIN 关联条件：
        # 它在外层 ON 子句生效，而 WITH 子查询里不允许相关引用，
        # 因此这类 $match 阶段要从子查询中剔除后再执行。
        sub_pipeline = []
        for stage in pipeline:
            if isinstance(stage, dict):
                spec = stage.get('$match')
                if (
                    isinstance(spec, dict)
                    and list(spec.keys()) == ['$expr']
                    and self._expr_is_lookup_join(spec['$expr'], let_map)
                ):
                    continue
            sub_pipeline.append(stage)

        # 构建子查询（与外层使用同一方言）
        from ...core.pipeline_runtime import PipelineRuntime
        sub_runtime = PipelineRuntime(from_table, dialect=context.dialect.name)
        sub_context = sub_runtime.execute(sub_pipeline)
        if sub_runtime.has_errors():
            raise ValueError(
                "sub-pipeline in $lookup failed: " + "; ".join(sub_runtime.get_errors())
            )
        sub_sql = sub_context.to_sql()

        # 子管道自带的 CTE（cte_N）与外层 CTE 命名空间冲突：重命名为 subcte_N
        if sub_context.cte_manager.ctes:
            sub_sql = re.sub(r'\bcte_(\d+)\b', r'subcte_\1', sub_sql)

        # 用 CTEManager 注册子查询（此前误用遗留 add_cte 导致渲染时丢失）
        cte_name = context.cte_manager.add_cte(sub_sql)

        # 重建 JOIN 关联条件
        # 注意：CTE 在 JOIN 中带了 as_field 别名，ON 子句必须引用别名而非 CTE 原名，
        # 否则 SQLite 会报 "no such column: cte_N.xxx"。
        outer_alias = context.from_alias or 't'
        join_condition = self._build_lookup_join_condition(
            pipeline, let_map, outer_alias, as_field, context.dialect
        )

        context.add_join('LEFT', cte_name, as_field, join_condition)

    @staticmethod
    def _expr_is_lookup_join(expr: Any, let_map: dict[str, str]) -> bool:
        """判断 $expr 是否为可推导的 JOIN 等值条件（$$letvar 与 $field 的 $eq）。"""
        if not isinstance(expr, dict) or len(expr) != 1:
            return False
        op = next(iter(expr.keys()))
        if op != '$eq':
            return False
        operands = expr[op]
        if not isinstance(operands, list) or len(operands) != 2:
            return False

        def ok(v: Any) -> bool:
            if not isinstance(v, str) or not v.startswith('$'):
                return False
            if v.startswith('$$'):
                return v[2:] in let_map and '.' not in v[2:]
            return '.' not in v[1:]

        return ok(operands[0]) and ok(operands[1])

    def _build_lookup_join_condition(
        self,
        pipeline: list[Any],
        let_map: dict[str, str],
        outer_alias: str,
        cte_name: str,
        dialect: Any,
    ) -> str:
        """
        从子管道的 $match/$expr 等值条件中提取关联字段，生成 JOIN ON 条件。
        未找到可推导的关联时抛出 ValueError —— 1=1 回退会产生笛卡尔积，
        语义上静默错误，绝不可接受。

        Raises:
            ValueError: 子管道中找不到 $expr/$eq 关联条件时
        """
        for stage in pipeline:
            if not isinstance(stage, dict):
                continue
            spec = stage.get('$match')
            if not isinstance(spec, dict):
                continue
            expr = spec.get('$expr')
            cond = self._extract_eq_condition(expr, let_map, outer_alias, cte_name, dialect)
            if cond:
                return cond
        raise ValueError(
            "Pipeline $lookup requires a derivable join condition: the sub-pipeline "
            "must contain {$match: {$expr: {$eq: [let-var-ref, field-ref]}}} "
            "(a 1=1 fallback would produce a Cartesian product)"
        )

    def _extract_eq_condition(
        self,
        expr: Any,
        let_map: dict[str, str],
        outer_alias: str,
        cte_name: str,
        dialect: Any,
    ) -> str | None:
        """从 {$expr: {$eq: [a, b]}} 中提取关联条件。"""
        if not isinstance(expr, dict) or len(expr) != 1:
            return None
        op = next(iter(expr.keys()))
        if op != '$eq':
            return None
        operands = expr[op]
        if not isinstance(operands, list) or len(operands) != 2:
            return None
        left, right = operands
        return self._classify_operands(left, right, let_map, outer_alias, cte_name, dialect)

    @classmethod
    def _classify_operands(
        cls,
        left: Any,
        right: Any,
        let_map: dict[str, str],
        outer_alias: str,
        cte_name: str,
        dialect: Any,
    ) -> str | None:
        def resolve(val: Any) -> str | None:
            if isinstance(val, str) and val.startswith('$$'):
                var = val[2:]
                outer_field = let_map.get(var)
                if outer_field is None:
                    return None
                return dialect.quote_ident_smart(f'{outer_alias}.{outer_field}')
            if isinstance(val, str) and val.startswith('$'):
                if '.' in val[1:]:
                    return None
                return dialect.quote_ident_smart(f'{cte_name}.{val[1:]}')
            return None

        l, r = resolve(left), resolve(right)
        if l and r:
            return f'{l} = {r}'
        return None
    
    def validate(self, stage_value: Any) -> bool:
        """
        验证 $lookup 阶段值。
        
        Args:
            stage_value: 阶段值
            
        Returns:
            是否有效
        """
        if not isinstance(stage_value, dict):
            return False
        
        # 检查必需字段
        if 'from' not in stage_value:
            return False
        if 'as' not in stage_value:
            return False
        
        # 检查是简单 lookup 还是管道 lookup
        has_pipeline = 'pipeline' in stage_value
        
        if has_pipeline:
            # 管道式 lookup 需要 let（可选）
            if 'let' in stage_value and not isinstance(stage_value['let'], dict):
                return False
            if not isinstance(stage_value['pipeline'], list):
                return False
        else:
            # 简单 lookup 需要 localField 和 foreignField
            if 'localField' not in stage_value:
                return False
            if 'foreignField' not in stage_value:
                return False
        
        return True
