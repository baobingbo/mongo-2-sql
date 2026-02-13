#!/usr/bin/env python3
"""
Mongo to SQL - README示例测试文件

将README.md中的所有示例集中在这个文件中进行测试
"""

from mongo_2_sql import convert_mongo_pipeline_to_sql

def print_separator(title):
    """打印分隔符"""
    print("=" * 60)
    print(f" {title} ")
    print("=" * 60)

def test_example_1_simple_query():
    """示例 1: 简单查询"""
    print_separator("示例 1: 简单查询")
    
    pipeline = [
        { "$match": { "status": "active" } }
    ]
    
    sql, metadata = convert_mongo_pipeline_to_sql(pipeline, "users")
    print("\nMongoDB Pipeline:")
    print(f"  {pipeline}")
    print("\n生成的 SQL:")
    print(sql)
    print()

def test_example_2_comparison_operators():
    """示例 2: 比较操作符"""
    print_separator("示例 2: 比较操作符")
    
    pipeline = [
        { "$match": { "age": { "$gte": 18, "$lt": 65 } } }
    ]
    
    sql, metadata = convert_mongo_pipeline_to_sql(pipeline, "users")
    print("\nMongoDB Pipeline:")
    print(f"  {pipeline}")
    print("\n生成的 SQL:")
    print(sql)
    print()

def test_example_3_logical_operators():
    """示例 3: 逻辑操作符"""
    print_separator("示例 3: 逻辑操作符")
    
    pipeline = [
        { 
            "$match": { 
                "$or": [
                    { "status": "active" },
                    { "status": "pending" }
                ]
            } 
        }
    ]
    
    sql, metadata = convert_mongo_pipeline_to_sql(pipeline, "users")
    print("\nMongoDB Pipeline:")
    print(f"  {pipeline}")
    print("\n生成的 SQL:")
    print(sql)
    print()

def test_example_4_group_aggregation():
    """示例 4: 分组聚合"""
    print_separator("示例 4: 分组聚合")
    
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

def test_example_5_string_concatenation():
    """示例 5: 字符串连接"""
    print_separator("示例 5: 字符串连接")
    
    pipeline = [
        { 
            "$project": { 
                "fullName": { "$concat": ["$firstName", " ", "$lastName"] }
            } 
        }
    ]
    
    sql, metadata = convert_mongo_pipeline_to_sql(pipeline, "users")
    print("\nMongoDB Pipeline:")
    print(f"  {pipeline}")
    print("\n生成的 SQL:")
    print(sql)
    print()
    
    # 额外展示预期的SQL格式（与README一致）
    print("README中预期的SQL格式:")
    print("SELECT ") 
    print("    CONCAT(")
    print("        t.firstName, ")
    print("        ' ', ")
    print("        t.lastName")
    print("    ) AS fullName")
    print("FROM users AS t")
    print()

def test_example_6_join_query():
    """示例 6: JOIN 查询"""
    print_separator("示例 6: JOIN 查询")
    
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
    
    # 额外展示预期的SQL格式（与README一致）
    print("README中预期的SQL格式:")
    print("SELECT ") 
    print("    *")
    print("FROM customers AS t")
    print("LEFT JOIN orders AS orders")
    print("    ON t._id = orders.customerId")
    print()

def test_complex_pipeline():
    """复杂管道示例"""
    print_separator("复杂管道示例")
    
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
        { "$project": { "_id": 1, "totalAmount": 1, "count": 1 } },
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
    
    # 打印元数据信息
    print("元数据信息:")
    for key, value in metadata.items():
        print(f"  {key}: {value}")
    print()

def run_all_examples():
    """运行所有示例"""
    print("\n" + "=" * 60)
    print(" Mongo to SQL - README 示例测试 ")
    print("=" * 60 + "\n")
    
    examples = [
        test_example_1_simple_query,
        test_example_2_comparison_operators,
        test_example_3_logical_operators,
        test_example_4_group_aggregation,
        test_example_5_string_concatenation,
        test_example_6_join_query,
        test_complex_pipeline,
    ]
    
    for example in examples:
        try:
            example()
        except Exception as e:
            print(f"Error in {example.__name__}: {e}")
            import traceback
            traceback.print_exc()
            print()

if __name__ == '__main__':
    test_complex_pipeline()