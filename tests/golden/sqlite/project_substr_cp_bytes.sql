WITH cte_1 AS (SELECT SUBSTR(t.name, (0) + 1, 2) AS cp, SUBSTR(t.name, -2, LENGTH(t.name)) AS bytes_neg FROM users AS t) SELECT * FROM cte_1 AS t
