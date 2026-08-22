WITH cte_1 AS (SELECT TRIM(t.name, ' ') AS n FROM users AS t) SELECT * FROM cte_1 AS t
