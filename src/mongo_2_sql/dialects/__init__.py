"""
SQL Dialects Package

提供多方言（SQLite / MySQL / PostgreSQL）的 SQL 函数差异抽象。

设计要点：
- ``SQLDialect`` 抽象基类定义所有方言相关的 SQL 片段生成方法。
- 各阶段 / 表达式解析器通过 ``context.dialect.<method>(...)`` 生成方言相关片段，
  从而与具体数据库解耦。
- 关系型核心算子（concat / trim / substr / date / type_check / 标识符引用）
  在三种方言下均有实现；JSON / 数组类算子在 SQLite 下完整实现，
  MySQL / PostgreSQL 本轮尚未支持，调用时会抛出 ``NotImplementedError``，
  由调用方捕获并回退到 SQLite 风格语法 + 产生 warning（便于后续补齐）。
"""

from .base import SQLDialect
from .mysql import MySQLDialect
from .postgres import PostgreSQLDialect
from .sqlite import SQLiteDialect

__all__ = [
    "MySQLDialect",
    "PostgreSQLDialect",
    "SQLDialect",
    "SQLiteDialect",
    "get_dialect",
]


# 方言名称 -> 方言类（统一小写归一）
_DIALECT_REGISTRY: dict[str, type[SQLDialect]] = {
    "sqlite": SQLiteDialect,
    "mysql": MySQLDialect,
    "mariadb": MySQLDialect,
    "postgresql": PostgreSQLDialect,
    "postgres": PostgreSQLDialect,
    "pg": PostgreSQLDialect,
}


def get_dialect(name: str | None) -> SQLDialect:
    """
    根据名称获取方言实例。

    Args:
        name: 方言名称（'sqlite' / 'mysql' / 'postgresql' 等），
              为空时默认返回 SQLite。

    Returns:
        SQLDialect 实例

    Raises:
        ValueError: 不支持的方言名称
    """
    key = (name or "sqlite").lower()
    dialect_cls = _DIALECT_REGISTRY.get(key)
    if dialect_cls is None:
        supported = ", ".join(sorted(_DIALECT_REGISTRY))
        raise ValueError(f"Unsupported dialect: '{name}'. Supported: {supported}")
    return dialect_cls()
