WITH cte_1 AS (SELECT (t.age + 10) AS x, (t.score - 1) AS y, (t.age * 2) AS z, ((t.score) * 1.0) / (2) AS w FROM users AS t) SELECT * FROM cte_1 AS t
