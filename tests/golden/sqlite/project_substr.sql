WITH cte_1 AS (SELECT SUBSTR(t.name, (0) + 1, 3) AS s FROM users AS t) SELECT * FROM cte_1 AS t
