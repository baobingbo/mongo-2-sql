WITH cte_1 AS (SELECT TRIM(BOTH ' ' FROM t.name) AS n FROM users AS t) SELECT * FROM cte_1 AS t
