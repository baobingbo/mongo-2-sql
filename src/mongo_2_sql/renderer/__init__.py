"""
Renderer Module

SQL 渲染器工厂。SQLite 与 MySQL / PostgreSQL 等其他方言统一使用通用
``SQLRenderer``（仅负责将 ``context.to_sql()`` 的结果做统一格式化；方言相关的
函数差异已由 ``RenderContext.dialect`` 在解析阶段处理，无需为 SQLite 单独建渲染器）。
"""

from .sql_renderer import SQLRenderer

__all__ = ['SQLRenderer', 'get_renderer']


def get_renderer(dialect: str):
    """
    依据方言名称返回渲染器实例。

    SQLite 与其他方言共用通用 ``SQLRenderer``（方言差异已由 dialect 在解析阶段处理，
    渲染层只负责将 ``context.to_sql()`` 做统一格式化）。

    Args:
        dialect: 方言名称（'sqlite' / 'mysql' / 'postgresql' 等）

    Returns:
        SQLRenderer 实例
    """
    return SQLRenderer()
