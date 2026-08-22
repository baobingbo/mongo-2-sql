WITH cte_1 AS (SELECT NULL AS _id, COUNT(*) AS total, AVG(t.score) AS avg_score, MIN(t.age) AS min_age, MAX(t.age) AS max_age FROM users AS t) SELECT * FROM cte_1 AS t
