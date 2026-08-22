WITH cte_1 AS (SELECT NULL AS _id, COUNT(*) AS n, MAX(t.age) AS max_age FROM (SELECT * FROM users AS t ORDER BY t.age DESC LIMIT 4) AS t) SELECT * FROM cte_1 AS t
