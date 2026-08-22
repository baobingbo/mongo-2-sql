"""
Group Stage Module

处理 MongoDB $group 阶段，对应 SQL 的 GROUP BY 子句。
"""

from .expr import GroupExpressionParser
from .stage import GroupStage

__all__ = ['GroupExpressionParser', 'GroupStage']
