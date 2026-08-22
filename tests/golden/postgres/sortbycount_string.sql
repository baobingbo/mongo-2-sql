WITH cte_1 AS (SELECT t.category AS _id, COUNT(*) AS count FROM users AS t WHERE 1=1 AND (t.score >= 70) GROUP BY t.category) SELECT * FROM cte_1 AS t ORDER BY t.count DESC
