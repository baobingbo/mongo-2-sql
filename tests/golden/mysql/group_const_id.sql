WITH cte_1 AS (SELECT 'all' AS _id, COUNT(*) AS n, COUNT(*) AS c FROM users AS t) SELECT * FROM cte_1 AS t
