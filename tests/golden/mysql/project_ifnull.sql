WITH cte_1 AS (SELECT COALESCE(t.score, -1) AS s FROM users AS t) SELECT * FROM cte_1 AS t
