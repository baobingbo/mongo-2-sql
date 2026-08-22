WITH cte_1 AS (SELECT CASE WHEN (t.score >= 90) THEN 'A' WHEN (t.score >= 60) THEN 'B' ELSE 'C' END AS tier FROM users AS t) SELECT * FROM cte_1 AS t
