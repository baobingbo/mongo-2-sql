WITH cte_1 AS (SELECT t.category AS _id, COUNT(*) AS n, SUM(t.score) AS sum_score FROM users AS t GROUP BY t.category) SELECT * FROM cte_1 AS t ORDER BY t._id ASC
