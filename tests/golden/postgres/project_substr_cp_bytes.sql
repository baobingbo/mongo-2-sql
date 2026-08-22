WITH cte_1 AS (SELECT SUBSTRING(t.name FROM (0) + 1 FOR 2) AS cp, SUBSTRING(t.name FROM (LENGTH(t.name) + (-2)) + 1 FOR LENGTH(t.name)) AS bytes_neg FROM users AS t) SELECT * FROM cte_1 AS t
