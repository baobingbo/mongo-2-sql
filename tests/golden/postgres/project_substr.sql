WITH cte_1 AS (SELECT SUBSTRING(t.name FROM (0) + 1 FOR 3) AS s FROM users AS t) SELECT * FROM cte_1 AS t
