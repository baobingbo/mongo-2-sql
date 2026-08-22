WITH cte_1 AS (SELECT t.category AS _id, COUNT(*) AS n FROM users AS t WHERE 1=1 AND (t.category = 'alpha') GROUP BY t.category) SELECT * FROM cte_1 AS t
