WITH cte_1 AS (SELECT SUM(t.score) AS sum_score, AVG(t.age) AS avg_age, MIN(t.score) AS min_score, MAX(t.age) AS max_age FROM users AS t) SELECT * FROM cte_1 AS t
