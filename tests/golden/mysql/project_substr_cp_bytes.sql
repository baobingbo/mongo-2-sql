WITH cte_1 AS (SELECT SUBSTRING(t.name, (0) + 1, 2) AS cp, SUBSTRING(t.name, (LENGTH(t.name) + (-2)) + 1, LENGTH(t.name)) AS bytes_neg FROM users AS t) SELECT * FROM cte_1 AS t
