WITH cte_1 AS (SELECT LENGTH(t.name) AS len_cp, LENGTH(t.name) AS len_bytes FROM users AS t) SELECT * FROM cte_1 AS t
