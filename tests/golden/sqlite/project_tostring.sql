WITH cte_1 AS (SELECT CAST(t.age AS TEXT) AS s FROM users AS t) SELECT * FROM cte_1 AS t
