"""
Generic SQL Renderer Module

MySQL / PostgreSQL 等方言的通用渲染器。

方言相关的函数差异已由 ``RenderContext.dialect`` 在解析阶段处理，
此处仅负责将 ``context.to_sql()`` 的结果做统一格式化（缩进美化）。
"""

import sqlparse


class SQLRenderer:
    """
    通用 SQL 渲染器（MySQL / PostgreSQL / 其他非 SQLite 方言）。
    """

    def render(self, context) -> str:
        """
        渲染 SQL 查询。

        Args:
            context: 渲染上下文（含 dialect 信息）

        Returns:
            格式化后的 SQL 字符串
        """
        sql = context.to_sql()
        return self.format_sql(sql)

    def format_sql(self, sql: str) -> str:
        """
        格式化 SQL。

        注意：不使用 ``keyword_case='upper'``，否则 sqlparse 会把用户定义的
        列别名（如 count / avg / sum）当关键字大写，破坏后续引用。

        Args:
            sql: SQL 字符串

        Returns:
            格式化后的 SQL
        """
        return sqlparse.format(sql, reindent=True)
