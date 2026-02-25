#!/usr/bin/env python3
"""
Mongo to SQL - Examples

使用示例和测试用例。
"""
import sys
from pathlib import Path

# 1. 添加项目根目录
project_root = Path(r"D:\projects\mongo-2-sql\mongo-2-sql\src")
sys.path.insert(0, str(project_root))

from mongo_2_sql import convert_mongo_pipeline_to_sql


def example_1_simple_match():
    """示例 1: 简单的 $match 查询"""
    print("=" * 60)
    print("示例 1: 简单的 $match 查询")
    print("=" * 60)
    
    pipeline = [
        { "$match": { "status": "active" } }
    ]
    
    sql, metadata = convert_mongo_pipeline_to_sql(pipeline, "users")
    print("\nMongoDB Pipeline:")
    print(f"  {pipeline}")
    print("\n生成的 SQL:")
    print(sql)
    print()


def example_2_comparison_operators():
    """示例 2: 比较操作符"""
    print("=" * 60)
    print("示例 2: 比较操作符")
    print("=" * 60)
    
    pipeline = [
        { 
            "$match": { 
                "age": { "$gte": 18, "$lt": 65 },
                "score": { "$gt": 80 }
            } 
        }
    ]
    
    sql, metadata = convert_mongo_pipeline_to_sql(pipeline, "students")
    print("\nMongoDB Pipeline:")
    print(f"  {pipeline}")
    print("\n生成的 SQL:")
    print(sql)
    print()


def example_3_logical_operators():
    """示例 3: 逻辑操作符"""
    print("=" * 60)
    print("示例 3: 逻辑操作符")
    print("=" * 60)
    
    pipeline = [
        { 
            "$match": { 
                "$or": [
                    { "status": "active" },
                    { "status": "pending" }
                ],
                "age": { "$gte": 18 }
            } 
        }
    ]
    
    sql, metadata = convert_mongo_pipeline_to_sql(pipeline, "users")
    print("\nMongoDB Pipeline:")
    print(f"  {pipeline}")
    print("\n生成的 SQL:")
    print(sql)
    print()


def example_4_in_operator():
    """示例 4: $in 操作符"""
    print("=" * 60)
    print("示例 4: $in 操作符")
    print("=" * 60)
    
    pipeline = [
        { 
            "$match": { 
                "category": { "$in": ["electronics", "books", "clothing"] },
                "status": { "$nin": ["deleted", "archived"] }
            } 
        }
    ]
    
    sql, metadata = convert_mongo_pipeline_to_sql(pipeline, "products")
    print("\nMongoDB Pipeline:")
    print(f"  {pipeline}")
    print("\n生成的 SQL:")
    print(sql)
    print()


def example_5_simple_project():
    """示例 5: 简单的 $project"""
    print("=" * 60)
    print("示例 5: 简单的 $project")
    print("=" * 60)
    
    pipeline = [
        { "$project": { "name": 1, "email": 1, "age": 1 } }
    ]
    
    sql, metadata = convert_mongo_pipeline_to_sql(pipeline, "users")
    print("\nMongoDB Pipeline:")
    print(f"  {pipeline}")
    print("\n生成的 SQL:")
    print(sql)
    print()


def example_6_project_with_expression():
    """示例 6: $project 带表达式"""
    print("=" * 60)
    print("示例 6: $project 带表达式")
    print("=" * 60)
    
    pipeline = [
        { 
            "$project": { 
                "fullName": { "$concat": ["$firstName", " ", "$lastName"] },
                "age": 1
            } 
        }
    ]
    
    sql, metadata = convert_mongo_pipeline_to_sql(pipeline, "users")
    print("\nMongoDB Pipeline:")
    print(f"  {pipeline}")
    print("\n生成的 SQL:")
    print(sql)
    print()


def example_7_simple_group():
    """示例 7: 简单的 $group"""
    print("=" * 60)
    print("示例 7: 简单的 $group")
    print("=" * 60)
    
    pipeline = [
        { 
            "$group": { 
                "_id": "$category",
                "count": { "$sum": 1 },
                "avgPrice": { "$avg": "$price" }
            } 
        }
    ]
    
    sql, metadata = convert_mongo_pipeline_to_sql(pipeline, "products")
    print("\nMongoDB Pipeline:")
    print(f"  {pipeline}")
    print("\n生成的 SQL:")
    print(sql)
    print()


def example_8_group_with_match():
    """示例 8: $group 结合 $match"""
    print("=" * 60)
    print("示例 8: $group 结合 $match")
    print("=" * 60)
    
    pipeline = [
        { "$match": { "status": "active" } },
        { 
            "$group": { 
                "_id": "$category",
                "total": { "$sum": "$amount" },
                "count": { "$sum": 1 }
            } 
        }
    ]
    
    sql, metadata = convert_mongo_pipeline_to_sql(pipeline, "orders")
    print("\nMongoDB Pipeline:")
    print(f"  {pipeline}")
    print("\n生成的 SQL:")
    print(sql)
    print()


def example_9_sort_and_limit():
    """示例 9: $sort 和 $limit"""
    print("=" * 60)
    print("示例 9: $sort 和 $limit")
    print("=" * 60)
    
    pipeline = [
        { "$sort": { "createdAt": -1, "name": 1 } },
        { "$limit": 10 }
    ]
    
    sql, metadata = convert_mongo_pipeline_to_sql(pipeline, "posts")
    print("\nMongoDB Pipeline:")
    print(f"  {pipeline}")
    print("\n生成的 SQL:")
    print(sql)
    print()


def example_10_complex_pipeline():
    """示例 10: 复杂管道"""
    print("=" * 60)
    print("示例 10: 复杂管道")
    print("=" * 60)
    
    pipeline = [
        { "$match": { "status": "active", "age": { "$gte": 18 } } },
        { "$project": { "name": 1, "category": 1, "amount": 1 } },
        { 
            "$group": { 
                "_id": "$category",
                "totalAmount": { "$sum": "$amount" },
                "count": { "$sum": 1 }
            } 
        },
        { "$sort": { "totalAmount": -1 } },
        { "$limit": 5 }
    ]
    
    sql, metadata = convert_mongo_pipeline_to_sql(pipeline, "transactions")
    print("\nMongoDB Pipeline:")
    for i, stage in enumerate(pipeline):
        print(f"  Stage {i+1}: {stage}")
    print("\n生成的 SQL:")
    print(sql)
    print()


def example_11_conditional_expression():
    """示例 11: 条件表达式"""
    print("=" * 60)
    print("示例 11: 条件表达式")
    print("=" * 60)
    
    pipeline = [
        { 
            "$project": { 
                "name": 1,
                "statusLabel": {
                    "$cond": {
                        "if": { "$eq": ["$status", "active"] },
                        "then": "Active",
                        "else": "Inactive"
                    }
                }
            } 
        }
    ]
    
    sql, metadata = convert_mongo_pipeline_to_sql(pipeline, "users")
    print("\nMongoDB Pipeline:")
    print(f"  {pipeline}")
    print("\n生成的 SQL:")
    print(sql)
    print()


def example_12_lookup():
    """示例 12: $lookup (JOIN)"""
    print("=" * 60)
    print("示例 12: $lookup (JOIN)")
    print("=" * 60)
    
    pipeline = [
        {
            "$lookup": {
                "from": "orders",
                "localField": "_id",
                "foreignField": "customerId",
                "as": "orders"
            }
        }
    ]
    
    sql, metadata = convert_mongo_pipeline_to_sql(pipeline, "customers")
    print("\nMongoDB Pipeline:")
    print(f"  {pipeline}")
    print("\n生成的 SQL:")
    print(sql)
    print()


def example_13_exists():
    """示例 13: $exists 操作符"""
    print("=" * 60)
    print("示例 13: $exists 操作符")
    print("=" * 60)
    
    pipeline = [
        { 
            "$match": { 
                "email": { "$exists": True },
                "deletedAt": { "$exists": False }
            } 
        }
    ]
    
    sql, metadata = convert_mongo_pipeline_to_sql(pipeline, "users")
    print("\nMongoDB Pipeline:")
    print(f"  {pipeline}")
    print("\n生成的 SQL:")
    print(sql)
    print()


def example_14_regex():
    """示例 14: $regex 操作符"""
    print("=" * 60)
    print("示例 14: $regex 操作符")
    print("=" * 60)
    
    pipeline = [
        { 
            "$match": { 
                "name": { "$regex": "^John" }
            } 
        }
    ]
    
    sql, metadata = convert_mongo_pipeline_to_sql(pipeline, "users")
    print("\nMongoDB Pipeline:")
    print(f"  {pipeline}")
    print("\n生成的 SQL:")
    print(sql)
    print()


def run_all_examples():
    """运行所有示例"""
    examples = [
        example_1_simple_match,
        example_2_comparison_operators,
        example_3_logical_operators,
        example_4_in_operator,
        example_5_simple_project,
        example_6_project_with_expression,
        example_7_simple_group,
        example_8_group_with_match,
        example_9_sort_and_limit,
        example_10_complex_pipeline,
        example_11_conditional_expression,
        example_12_lookup,
        example_13_exists,
        example_14_regex,
    ]
    
    print("\n" + "=" * 60)
    print("Mongo to SQL - 使用示例")
    print("=" * 60 + "\n")
    
    for example in examples:
        try:
            example()
        except Exception as e:
            print(f"Error in {example.__name__}: {e}")
            import traceback
            traceback.print_exc()
            print()


if __name__ == '__main__':
    run_all_examples()
