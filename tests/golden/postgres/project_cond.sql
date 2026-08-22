WITH cte_1 AS (SELECT CASE WHEN (t.score >= 90) THEN 'A' ELSE 'B' END AS grade, CASE WHEN (t.age >= 25) THEN 'senior' ELSE 'junior' END AS lvl FROM users AS t) SELECT * FROM cte_1 AS t
