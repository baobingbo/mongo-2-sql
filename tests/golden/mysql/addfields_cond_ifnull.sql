WITH cte_1 AS (SELECT CASE WHEN (t.score >= 90) THEN TRUE ELSE FALSE END AS vip, COALESCE(t.score, 0) AS score2, * FROM users AS t) SELECT * FROM cte_1 AS t
